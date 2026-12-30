"""GDP nowcast: real-time inputs, out-of-sample back-test, live quarter. Synthetic vintages only."""

import csv
import json
import random

from bwstats import nowcast as nc


def test_quarter_helpers():
    assert nc.q_of("2026-09") == "2026-Q3" and nc.q_of("2026-01") == "2026-Q1"
    assert nc.q_add("2026-Q1", -1) == "2025-Q4" and nc.q_add("2025-Q4", 4) == "2026-Q4"
    assert nc.q_months("2026-Q3") == ["2026-07", "2026-08", "2026-09"]


def test_ols_recovers_coefficients():
    rng = random.Random(1)
    X = [[rng.uniform(-10, 10) for _ in range(3)] for _ in range(40)]
    y = [1.5 + 0.3 * a - 0.2 * b + 0.05 * c for a, b, c in X]
    beta = nc.ols(X, y)
    assert [round(b, 6) for b in beta] == [1.5, 0.3, -0.2, 0.05]


def test_first_print_growth_uses_each_quarters_own_release():
    rows = [
        {"release": "2025-Q1", "period": "2024-Q1", "measure": "gdp", "value": "100"},
        {"release": "2025-Q1", "period": "2025-Q1", "measure": "gdp", "value": "104"},
        {"release": "2025-Q2", "period": "2025-Q1", "measure": "gdp", "value": "110"},  # later revision: ignored
        {"release": "2025-Q2", "period": "2024-Q1", "measure": "gdp", "value": "100"},
    ]
    assert {q: round(v, 9) for q, v in nc.gdp_first_growth(rows).items()} == {"2025-Q1": 4.0}
    assert {q: round(v, 9) for q, v in nc.gdp_latest_growth(rows).items()} == {"2025-Q1": 10.0}


def test_trade_indicators_from_the_quarters_last_digest():
    rows = []
    for rel, scale in (("2025-03", 1.0), ("2025-04", 9.0)):  # the April digest must not be used for Q1
        for m in ("2024-01", "2024-02", "2024-03"):
            rows += [{"release": rel, "month": m, "measure": f, "value": "100"} for f in nc.FEATURES]
        for m in ("2025-01", "2025-02", "2025-03"):
            rows += [{"release": rel, "month": m, "measure": f, "value": str(110 * scale)} for f in nc.FEATURES]
    feats = nc.trade_indicators(rows)
    assert set(feats) == {"2025-Q1"}
    assert {f: round(v, 6) for f, v in feats["2025-Q1"].items()} == {f: 10.0 for f in nc.FEATURES}


def _synthetic(n_quarters: int = 30, live: bool = True):
    """GDP growth = 1 + 0.2 * diamond growth (+ small noise); trade digests for every quarter's last month."""
    rng = random.Random(3)
    g_rows, t_rows = [], []
    q = "2016-Q1"
    level = {nc.q_add(q, -k): 1000.0 for k in range(1, 5)}
    for i in range(n_quarters + (1 if live else 0)):
        d = rng.uniform(-30, 30)
        growth = 1 + 0.2 * d + rng.uniform(-0.3, 0.3)
        level[q] = level[nc.q_add(q, -4)] * (1 + growth / 100)
        rel_month = nc.q_months(q)[-1]
        for f, gr in (("diamond_exports", d), ("non_diamond_exports", rng.uniform(-5, 5)), ("imports_cif", rng.uniform(-5, 5))):
            for m_now, m_then in zip(nc.q_months(q), nc.q_months(nc.q_add(q, -4))):
                t_rows.append({"release": rel_month, "month": m_then, "measure": f, "value": "100"})
                t_rows.append({"release": rel_month, "month": m_now, "measure": f, "value": str(100 * (1 + gr / 100))})
        if i < n_quarters:  # the last quarter has trade data but no GDP release yet
            for p in (q, nc.q_add(q, -4)):
                g_rows.append({"release": q, "base": "2016", "period": p, "measure": "gdp", "value": str(level[p])})
        q = nc.q_add(q, 1)
    return g_rows, t_rows


def test_backtest_is_out_of_sample_and_beats_no_change_when_signal_is_real():
    g, t = _synthetic()
    first, feats = nc.gdp_first_growth(g), nc.trade_indicators(t)
    rows = nc.backtest(first, feats)
    assert rows[0]["train_quarters"] == nc.MIN_TRAIN
    assert all(r["train_quarters"] == nc.MIN_TRAIN + i for i, r in enumerate(rows))
    s = nc.summarise(rows, "actual_first")
    assert s["mae_nowcast"] < 0.5 < s["mae_no_change"] and s["gain_ci"][0] > 0


def test_run_writes_live_nowcast(tmp_path):
    g, t = _synthetic()
    for name, rows in (("gdp_all_vintages.csv", g), ("trade_all_vintages.csv", t)):
        with open(tmp_path / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    out = nc.run(tmp_path)
    live = out["live"]
    assert live["quarter"] == "2023-Q3" and live["last_published_quarter"] == "2023-Q2"
    assert live["likely_low"] <= live["nowcast"] <= live["likely_high"]
    saved = json.loads((tmp_path / "nowcast.json").read_text())
    assert saved["backtest"] and saved["all_quarters"]["quarters"] == len(saved["backtest"])


def test_no_live_nowcast_when_gdp_has_caught_up(tmp_path):
    """A past quarter with no first print is a gap in the record, not a quarter waiting for its release."""
    g, t = _synthetic(live=False)
    g = [r for r in g if r["release"] != "2022-Q2"]
    for name, rows in (("gdp_all_vintages.csv", g), ("trade_all_vintages.csv", t)):
        with open(tmp_path / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    assert nc.run(tmp_path)["live"] is None
    assert json.loads((tmp_path / "nowcast.json").read_text())["live"] is None
