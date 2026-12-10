import type { MetricsResponse } from "./types";

/** Static demo metrics, measured by ml/backtest.py (docs/backtest.json: 2,000-SKU sample, seed 42).
 * Importance is LightGBM gain share of the horizon-safe model trained for the latest origin (2016-04-25).
 * There is no MLflow run behind these numbers, so run_id names the backtest and val_rmse is left empty. */
export const STATIC_METRICS: MetricsResponse = {
  run_id: "backtest-horizon-safe",
  run_date: "2016-04-25",
  val_wrmsse: 0.829, // horizon-safe backtest mean over 4 origins; the old 0.6356 leaked short lags
  val_rmse: null,
  n_skus: 2000,
  shap_importance: {
    rmean_56_h: 0.5615,
    rmean_28_h: 0.1741,
    item_id: 0.172,
    rmean_7_h: 0.0256,
    lag_364: 0.0124,
    rstd_28_h: 0.0105,
    price_momentum_h: 0.0073,
    day_of_week: 0.0065,
    dept_id: 0.0057,
    lag_28: 0.0048,
  },
  backtest: {},
};
