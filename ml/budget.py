"""Order quantities per item-store under a fixed inventory budget, scored on the sales that followed.

    python -m ml.backtest       # first: writes data/processed/backtest_forecasts.parquet
    python -m ml.budget         # -> docs/budget_orders.json

Decision window: the last backtest origin (28 days). For each series the 28-day demand is modelled
as Normal(mu, sigma): mu is the sum of the horizon-safe LightGBM forecast, and sigma = k * sqrt(mu),
with one dispersion k fitted on the 28-day errors of the earlier origins (never on the decision
window). Unconstrained orders are the category service-level quantile, mu + z * sigma, with z from
config/inventory_params.json. Unit cost = sell price x (1 - category margin); the margins are
assumptions, listed in MARGINS.

With a budget below the unconstrained cost, two policies spend the same money:
  proportional  every order scaled by the same factor
  marginal      units added one at a time to whichever series has the highest expected sales
                dollars per dollar of cost for its next unit, price * P(D > q) / cost, never past
                its unconstrained order. Expected sales are separable and concave in q, so this
                greedy allocation is optimal for the model up to the last unit.
Both are scored on the actual sales of the decision window, from zero starting stock.
"""

from __future__ import annotations

import heapq
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

FORECASTS = Path("data/processed/backtest_forecasts.parquet")
OUT = Path("docs/budget_orders.json")
CONFIG = Path("config/inventory_params.json")
MARGINS = {"FOODS": 0.30, "HOUSEHOLD": 0.35, "HOBBIES": 0.40}  # assumed gross margins
BUDGET_SHARES = (0.5, 0.7, 0.9)


def fit_dispersion(totals: pd.DataFrame) -> float:
    """k such that Var(actual - mu) ~= k^2 * mu over series-windows with mu > 0."""
    t = totals[totals["mu"] > 0]
    return float(np.sqrt(np.mean((t["actual"] - t["mu"]) ** 2 / t["mu"])))


def window_totals(forecasts: pd.DataFrame, pred_col: str = "lgbm_safe") -> pd.DataFrame:
    return (forecasts.groupby(["origin", "sku_id"])
            .agg(mu=(pred_col, "sum"), actual=("sales", "sum"), price=("sell_price", "mean"))
            .reset_index())


def plan_inputs(decision: pd.DataFrame, k: float, config: dict) -> pd.DataFrame:
    d = decision.copy()
    d["category"] = d["sku_id"].str.split("_").str[0]
    d["sigma"] = k * np.sqrt(d["mu"].clip(lower=1.0))
    d["z"] = d["category"].map(lambda c: config.get(c, config["default"])["service_level_z"])
    d["cost"] = d["price"] * (1 - d["category"].map(MARGINS))
    d["q_full"] = np.ceil(np.maximum(d["mu"] + d["z"] * d["sigma"], 0)).astype(int)
    return d.reset_index(drop=True)


def proportional(d: pd.DataFrame, budget: float) -> np.ndarray:
    full_cost = float((d["cost"] * d["q_full"]).sum())
    q = np.floor(d["q_full"].to_numpy() * min(1.0, budget / full_cost)).astype(int)
    return q


def marginal(d: pd.DataFrame, budget: float) -> np.ndarray:
    mu, sigma = d["mu"].to_numpy(), d["sigma"].to_numpy()
    price, cost, cap = d["price"].to_numpy(), d["cost"].to_numpy(), d["q_full"].to_numpy()
    q = np.zeros(len(d), dtype=int)

    def ratio(i: int) -> float:  # expected sales dollars of unit q+1, per dollar of cost
        return price[i] * norm.sf((q[i] + 0.5 - mu[i]) / sigma[i]) / cost[i]

    heap = [(-ratio(i), i) for i in range(len(d)) if cap[i] > 0 and cost[i] > 0]
    heapq.heapify(heap)
    spent = 0.0
    while heap:
        _, i = heapq.heappop(heap)
        if spent + cost[i] > budget:
            continue  # this unit does not fit; cheaper units elsewhere still might
        q[i] += 1
        spent += cost[i]
        if q[i] < cap[i]:
            heapq.heappush(heap, (-ratio(i), i))
    return q


def score(d: pd.DataFrame, q: np.ndarray) -> dict:
    actual, price, cost = d["actual"].to_numpy(), d["price"].to_numpy(), d["cost"].to_numpy()
    served = np.minimum(actual, q)
    return {
        "spend": round(float((cost * q).sum()), 2),
        "units_ordered": int(q.sum()),
        "sales_dollars_served": round(float((price * served).sum()), 2),
        "dollar_fill_rate": float((price * served).sum() / (price * actual).sum()),
        "unit_fill_rate": float(served.sum() / actual.sum()),
        "series_short": int((actual > q).sum()),
        "leftover_cost": round(float((cost * np.maximum(q - actual, 0)).sum()), 2),
    }


def run(forecasts: pd.DataFrame, config: dict, shares: tuple[float, ...] = BUDGET_SHARES) -> dict:
    totals = window_totals(forecasts)
    decision_origin = totals["origin"].max()
    k = fit_dispersion(totals[totals["origin"] < decision_origin])
    d = plan_inputs(totals[totals["origin"] == decision_origin], k, config)
    full_cost = float((d["cost"] * d["q_full"]).sum())
    out = {
        "decision_window_start": pd.Timestamp(decision_origin).date().isoformat(),
        "series": int(len(d)), "dispersion_k": k,
        "dispersion_fitted_on": sorted(pd.Timestamp(o).date().isoformat()
                                       for o in totals["origin"].unique() if o < decision_origin),
        "margins_assumed": MARGINS, "unconstrained": {"budget": round(full_cost, 2),
                                                       **score(d, d["q_full"].to_numpy())},
        "budgets": [],
    }
    for share in shares:
        budget = share * full_cost
        prop, marg = score(d, proportional(d, budget)), score(d, marginal(d, budget))
        out["budgets"].append({"share": share, "budget": round(budget, 2),
                               "proportional": prop, "marginal": marg,
                               "extra_sales_dollars": round(marg["sales_dollars_served"]
                                                            - prop["sales_dollars_served"], 2)})
    return out


def main() -> None:
    report = run(pd.read_parquet(FORECASTS), json.loads(CONFIG.read_text()))
    OUT.write_text(json.dumps(report, indent=2) + "\n")
    u = report["unconstrained"]
    print(f"k {report['dispersion_k']:.3f}; unconstrained ${u['budget']:,.0f} "
          f"fill {u['dollar_fill_rate']:.1%}")
    for b in report["budgets"]:
        print(f"{b['share']:.0%} budget ${b['budget']:,.0f}: proportional fill "
              f"{b['proportional']['dollar_fill_rate']:.1%}, marginal {b['marginal']['dollar_fill_rate']:.1%}"
              f" (+${b['extra_sales_dollars']:,.0f}); short series {b['proportional']['series_short']}"
              f" vs {b['marginal']['series_short']}")


if __name__ == "__main__":
    main()
