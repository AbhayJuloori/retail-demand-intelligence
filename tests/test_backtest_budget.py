from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ml.backtest import HORIZON, SAFE_FEATURES, safe_features, wrmsse
from ml.budget import fit_dispersion, marginal, plan_inputs, proportional, run, score
from ml.pipeline import make_synthetic_data, preprocess

CONFIG = json.loads((Path(__file__).resolve().parents[1] / "config" / "inventory_params.json").read_text())


def _tidy(n_skus: int = 6) -> pd.DataFrame:
    sales, prices, calendar = make_synthetic_data(n_skus=n_skus)
    return preprocess(sales, prices, calendar)


def test_safe_features_ignore_sales_inside_the_horizon():
    tidy = _tidy()
    tidy["date"] = pd.to_datetime(tidy["date"])
    origin = tidy["date"].max() - pd.Timedelta(days=HORIZON - 1)
    before = safe_features(tidy)
    changed = tidy.copy()
    changed.loc[changed["date"] >= origin, "sales"] = 999.0  # rewrite the 28 days being forecast
    after = safe_features(changed)
    cols = [c for c in SAFE_FEATURES if c not in ("sell_price",)]
    a = before[before["date"] >= origin][cols].reset_index(drop=True)
    b = after[after["date"] >= origin][cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)


def test_wrmsse_perfect_and_naive():
    dates = pd.date_range("2024-01-01", periods=60)
    hist = pd.DataFrame({"sku_id": "A", "date": dates[:32], "sales": np.tile([1.0, 3.0], 16),
                         "sell_price": 2.0})
    window = pd.DataFrame({"sku_id": "A", "date": dates[32:60], "sales": np.tile([1.0, 3.0], 14)})
    window["perfect"] = window["sales"]
    window["flat"] = 2.0
    assert wrmsse(hist, window, "perfect")["wrmsse"] == 0.0
    # scale = mean squared one-day change = 4; flat error is 1 every day -> RMSSE sqrt(1/4)
    assert abs(wrmsse(hist, window, "flat")["wrmsse"] - 0.5) < 1e-12


def _plan(n: int = 40, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    cats = rng.choice(["FOODS_1_001_CA_1", "HOBBIES_1_002_TX_1", "HOUSEHOLD_2_003_WI_2"], size=n)
    decision = pd.DataFrame({"sku_id": [f"{c}_{i}" for i, c in enumerate(cats)],
                             "mu": rng.gamma(2.0, 20.0, n), "price": rng.uniform(1, 20, n)})
    decision["actual"] = rng.poisson(decision["mu"])
    return plan_inputs(decision, k=1.5, config=CONFIG)


def test_budget_policies_spend_within_budget_and_marginal_wins_in_expectation():
    from scipy.stats import norm

    d = _plan()
    full = float((d["cost"] * d["q_full"]).sum())
    for share in (0.4, 0.7):
        budget = share * full
        qp, qm = proportional(d, budget), marginal(d, budget)
        assert (d["cost"] * qp).sum() <= budget + 1e-9 and (d["cost"] * qm).sum() <= budget + 1e-9
        assert (qm <= d["q_full"]).all()

        def expected_sales(q):  # E[min(D, q)] under the plan's normal model, by summing P(D > j)
            return sum(d["price"][i] * norm.sf((np.arange(q[i]) + 0.5 - d["mu"][i]) / d["sigma"][i]).sum()
                       for i in range(len(d)))

        assert expected_sales(qm) >= expected_sales(qp)


def test_full_budget_orders_the_unconstrained_quantities():
    d = _plan()
    full = float((d["cost"] * d["q_full"]).sum())
    assert (marginal(d, full + 1e-6) == d["q_full"]).all()
    assert (proportional(d, full) == d["q_full"]).all()
    s = score(d, d["q_full"].to_numpy())
    assert 0 <= s["dollar_fill_rate"] <= 1


def test_dispersion_fit_and_run_use_only_earlier_windows():
    rng = np.random.default_rng(1)
    rows = []
    for o, origin in enumerate(pd.to_datetime(["2016-03-28", "2016-04-25", "2016-05-23"])):
        for s in range(30):
            mu = 2.0 + s % 5
            for day in range(HORIZON):
                sales = rng.poisson(mu) if o < 2 else 50  # decision window is wildly off
                rows.append({"origin": origin, "sku_id": f"FOODS_1_{s:03d}_CA_1",
                             "date": origin + pd.Timedelta(days=day), "sales": sales,
                             "sell_price": 3.0, "lgbm_safe": mu, "snaive_7": mu})
    forecasts = pd.DataFrame(rows)
    report = run(forecasts, CONFIG, shares=(0.5,))
    assert report["dispersion_fitted_on"] == ["2016-03-28", "2016-04-25"]
    assert 0.5 < report["dispersion_k"] < 2.0  # Poisson-like errors, not the decision window's
    assert fit_dispersion(pd.DataFrame({"mu": [4.0], "actual": [6.0]})) == 1.0
