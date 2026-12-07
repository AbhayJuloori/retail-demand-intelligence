"""Rolling-origin backtest with horizon-safe features, scored with bottom-level WRMSSE.

    python -m ml.backtest                      # 2,000-series sample, 3 origins -> docs/backtest.json

The original validation scored the last 28 days with features such as lag_1, lag_3 and 7-day
rolling means computed from actual sales inside those 28 days. A real 28-day forecast does not have
them. Here every lag and rolling feature is shifted by at least the 28-day horizon, so a forecast
made at an origin uses only sales before that origin (prices and the calendar are treated as known
in advance). The same model with the original lag-1 features is scored too, to show how much the
leak flattered the result.

Both models train on the 730 days before each origin.

Metric: RMSSE per series (squared error over 28 days, scaled by the series' mean squared one-day
change before the origin, from its first sale), weighted by each series' sales dollars in the 28
days before the origin. This is the M5 formula at the item-store level only, not the full
12-level hierarchy, so it is not comparable with M5 leaderboard scores.
"""

from __future__ import annotations

import json
import time
from pathlib import Path


import lightgbm as lgb
import numpy as np
import pandas as pd

from ml.forecasting import FEATURE_COLUMNS, LIGHTGBM_NUM_BOOST_ROUND
from ml.pipeline import engineer_features, preprocess

HORIZON = 28
SAMPLE = 2000
SEED = 42
ORIGINS = 3
OUT = Path("docs/backtest.json")
# LightGBM's default thread count deadlocked building the training Dataset on an M-series Mac (0% CPU,
# stuck in __init_from_np2d with a high-cardinality categorical); an explicit num_threads avoids it.
# OMP_NUM_THREADS alone did not.
NUM_THREADS = 4
TRAIN_DAYS = 730  # both models train on the two years before each origin (keeps memory bounded)
SAFE_LAGS = (28, 35, 42, 49, 56, 91, 182, 364)
CATEGORICAL = ["dept_id", "cat_id", "state_id", "item_id"]
SAFE_FEATURES = [
    *(f"lag_{lag}" for lag in SAFE_LAGS),
    "rmean_7_h", "rmean_28_h", "rmean_56_h", "rstd_28_h", "store_rmean_28_h",
    "day_of_week", "month", "week_of_year", "day_of_month", "dept_id", "cat_id", "state_id",
    "item_id", "snap_flag", "has_event", "event_cultural", "event_national", "event_religious",
    "event_sporting", "sell_price", "price_momentum_h",
]


def load_sample(data_dir: Path = Path("data/raw"), sample: int = SAMPLE, seed: int = SEED) -> pd.DataFrame:
    """Tidy sales for a seeded sample of item-store series (sales_train_evaluation: d_1 to d_1941)."""
    sales = pd.read_csv(data_dir / "sales_train_evaluation.csv")
    sku = sales["item_id"] + "_" + sales["store_id"]
    skus = sorted(sku.unique().tolist())
    rng = np.random.default_rng(seed)
    keep = set(rng.choice(skus, size=min(sample, len(skus)), replace=False).tolist())
    sales = sales[sku.isin(keep)]
    prices = pd.read_csv(data_dir / "sell_prices.csv")
    prices = prices[prices["store_id"].isin(sales["store_id"].unique())
                    & prices["item_id"].isin(sales["item_id"].unique())]
    calendar = pd.read_csv(data_dir / "calendar.csv")
    return preprocess(sales, prices, calendar)


def safe_features(tidy: pd.DataFrame, horizon: int = HORIZON) -> pd.DataFrame:
    """Calendar, price and hierarchy features from engineer_features, plus lag and rolling features
    shifted by at least the horizon. Rows before each series' first sale are dropped (the item was
    not on sale yet), which also keeps them out of the RMSSE scale."""
    base = engineer_features(tidy)  # calendar, SNAP, events, hierarchy codes, sell_price
    keep = ["sku_id", "date", "sales", "day_of_week", "month", "week_of_year", "day_of_month",
            *CATEGORICAL, "snap_flag", "has_event", "event_cultural", "event_national",
            "event_religious", "event_sporting", "sell_price", *FEATURE_COLUMNS]
    base = base[list(dict.fromkeys(keep))]  # leaky FEATURE_COLUMNS kept for the comparison model
    df = tidy[["sku_id", "date", "sales", "sell_price", "store_id"]].copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(["sku_id", "date"]).reset_index(drop=True)
    g = df.groupby("sku_id", sort=False)["sales"]
    for lag in SAFE_LAGS:
        df[f"lag_{lag}"] = g.shift(lag)
    shifted = g.shift(horizon)
    sg = shifted.groupby(df["sku_id"], sort=False)
    df["rmean_7_h"] = sg.transform(lambda s: s.rolling(7, min_periods=1).mean())
    df["rmean_28_h"] = sg.transform(lambda s: s.rolling(28, min_periods=1).mean())
    df["rmean_56_h"] = sg.transform(lambda s: s.rolling(56, min_periods=1).mean())
    df["rstd_28_h"] = sg.transform(lambda s: s.rolling(28, min_periods=2).std())
    store = df.groupby(["store_id", "date"])["sales"].mean().rename("m").reset_index()
    store = store.sort_values(["store_id", "date"])
    store["store_rmean_28_h"] = store.groupby("store_id")["m"].transform(
        lambda s: s.shift(horizon).rolling(28, min_periods=1).mean())
    df = df.merge(store[["store_id", "date", "store_rmean_28_h"]], on=["store_id", "date"], how="left")
    price_ref = df.groupby("sku_id", sort=False)["sell_price"].transform(
        lambda s: s.shift(horizon).rolling(28, min_periods=1).mean())
    df["price_momentum_h"] = (df["sell_price"] / price_ref).replace([np.inf, -np.inf], np.nan).fillna(1.0)
    first_sale = df["date"].where(df["sales"] > 0).groupby(df["sku_id"]).transform("min")
    df = df[df["date"] >= first_sale].drop(columns=["store_id", "sell_price"])
    # lag_28 ... lag_364 exist in both frames with the same definition; keep this frame's copy
    shared = [c for c in base.columns if c in df.columns and c not in ("sku_id", "date")]
    out = df.merge(base.drop(columns=shared), on=["sku_id", "date"], how="inner")
    return out.sort_values(["sku_id", "date"]).reset_index(drop=True)


def train_safe(train: pd.DataFrame) -> lgb.Booster:
    data = train.dropna(subset=["lag_364", "sales"])
    features = data[SAFE_FEATURES].astype({c: "float32" for c in SAFE_FEATURES if c not in CATEGORICAL})
    dataset = lgb.Dataset(features, label=data["sales"], categorical_feature=CATEGORICAL)
    params = {"objective": "tweedie", "tweedie_variance_power": 1.5, "num_leaves": 31,
              "learning_rate": 0.05, "verbose": -1, "seed": SEED, "num_threads": NUM_THREADS}
    return lgb.train(params, dataset, num_boost_round=LIGHTGBM_NUM_BOOST_ROUND)


def train_leaky(train: pd.DataFrame) -> lgb.Booster:
    """The original setup (ml.forecasting.train_lightgbm: same features and parameters), with an
    explicit thread count. Its lag_1, lag_3 and 7-day features read actual sales inside the window."""
    data = train.dropna(subset=FEATURE_COLUMNS + ["sales"])
    dataset = lgb.Dataset(data[FEATURE_COLUMNS], label=data["sales"], categorical_feature=CATEGORICAL)
    params = {"objective": "tweedie", "tweedie_variance_power": 1.5, "metric": "tweedie",
              "num_leaves": 31, "learning_rate": 0.05, "verbose": -1, "num_threads": NUM_THREADS}
    return lgb.train(params, dataset, num_boost_round=LIGHTGBM_NUM_BOOST_ROUND)


def wrmsse(history: pd.DataFrame, window: pd.DataFrame, pred_col: str) -> dict:
    """Bottom-level WRMSSE. history: rows before the origin; window: the 28 scored rows per series."""
    h = history.sort_values(["sku_id", "date"])
    scale = (h.groupby("sku_id", sort=False)["sales"].diff() ** 2).groupby(h["sku_id"]).mean()
    last = h[h["date"] > h["date"].max() - pd.Timedelta(days=HORIZON)]
    dollars = (last["sales"] * last["sell_price"]).groupby(last["sku_id"]).sum()
    err = ((window["sales"] - window[pred_col]) ** 2).groupby(window["sku_id"]).mean()
    frame = pd.DataFrame({"scale": scale, "dollars": dollars, "mse": err}).dropna()
    frame = frame[frame["scale"] > 0]
    rmsse = np.sqrt(frame["mse"] / frame["scale"])
    weights = frame["dollars"] / frame["dollars"].sum()
    return {"wrmsse": float((weights * rmsse).sum()), "series": int(len(frame)),
            "mean_rmsse": float(rmsse.mean())}


def run(df: pd.DataFrame, origins: int = ORIGINS) -> tuple[dict, pd.DataFrame]:
    """Score each origin; returns the report and the per-row forecasts of every window."""
    last_day = df["date"].max()
    windows, rows = [], []
    for k in reversed(range(origins)):
        origin = last_day - pd.Timedelta(days=HORIZON * (k + 1) - 1)
        end = origin + pd.Timedelta(days=HORIZON - 1)
        history = df[df["date"] < origin]
        train = history[history["date"] >= origin - pd.Timedelta(days=TRAIN_DAYS)]
        window = df[(df["date"] >= origin) & (df["date"] <= end)].copy()
        started = time.perf_counter()
        window["lgbm_safe"] = np.clip(train_safe(train).predict(window[SAFE_FEATURES]), 0, None)
        # the original setup: lag_1 etc. read actual sales inside the window
        leaky = train_leaky(train)
        window["lgbm_leaky"] = np.clip(leaky.predict(window[FEATURE_COLUMNS]), 0, None)
        last_week = train[train["date"] > origin - pd.Timedelta(days=7)]
        weekly = last_week.assign(dow=last_week["date"].dt.dayofweek).set_index(["sku_id", "dow"])["sales"]
        key = pd.MultiIndex.from_arrays([window["sku_id"], window["date"].dt.dayofweek])
        window["snaive_7"] = weekly.reindex(key).fillna(0.0).to_numpy()
        window["snaive_364"] = window["lag_364"].fillna(0.0)
        hist = history[["sku_id", "date", "sales", "sell_price"]]  # RMSSE scale: full history
        windows.append({
            "origin": origin.date().isoformat(), "end": end.date().isoformat(),
            "train_rows": int(len(train)),
            "train_start": train["date"].min().date().isoformat(),
            **{m: wrmsse(hist, window, m) for m in ("snaive_7", "snaive_364", "lgbm_safe", "lgbm_leaky")},
            "seconds": round(time.perf_counter() - started, 1),
        })
        rows.append(window[["sku_id", "date", "sales", "sell_price", "lgbm_safe", "snaive_7"]]
                    .assign(origin=origin))
    models = ("snaive_7", "snaive_364", "lgbm_safe", "lgbm_leaky")
    report = {
        "horizon_days": HORIZON, "series_sample": int(df["sku_id"].nunique()), "seed": SEED,
        "metric": "bottom-level (item-store) WRMSSE, dollar-weighted on the 28 days before origin",
        "windows": windows,
        "mean_wrmsse": {m: float(np.mean([w[m]["wrmsse"] for w in windows])) for m in models},
    }
    return report, pd.concat(rows, ignore_index=True)


def main() -> None:
    df = safe_features(load_sample())
    report, forecasts = run(df)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2) + "\n")
    forecasts.to_parquet("data/processed/backtest_forecasts.parquet", index=False)
    for w in report["windows"]:
        print(w["origin"], {m: round(w[m]["wrmsse"], 3) for m in ("snaive_7", "snaive_364", "lgbm_safe", "lgbm_leaky")})
    print("mean", {m: round(v, 3) for m, v in report["mean_wrmsse"].items()})


if __name__ == "__main__":
    main()
