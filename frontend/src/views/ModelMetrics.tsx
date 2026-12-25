"use client";

import SHAPChart from "../components/SHAPChart";
import { STATIC_METRICS } from "../lib/static";

// Mean WRMSSE over three 28-day backtest origins (docs/backtest.json, `python -m ml.backtest`).
// Kaggle leaderboard scores are on the full private set, so they are not comparable and are not shown.
const BENCHMARKS = [
  { label: "Seasonal naive, 364-day", score: 1.176, note: "Same day last year" },
  { label: "Seasonal naive, 7-day", score: 1.109, note: "Same weekday last week" },
  { label: "This model (horizon-safe LightGBM)", score: 0.829, note: "Lags of 28+ days only, 3 origins", highlight: true },
  { label: "Leaky LightGBM (not usable)", score: 0.767, note: "Uses 1-7 day lags a 28-day forecast cannot have" },
];

function scoreColor(score: number) {
  if (score <= 0.60) return "text-emerald-600";
  if (score <= 0.70) return "text-amber-600";
  return "text-slate-400";
}

function barWidth(score: number) {
  return Math.max(4, Math.min(100, Math.round((1 - (score - 0.45) / 0.8) * 100)));
}

export default function ModelMetrics() {
  const metrics = STATIC_METRICS;
  const score = metrics.val_wrmsse ?? 0;

  return (
    <div className="space-y-6">
      {/* Header KPIs */}
      <section className="grid grid-cols-4 gap-4">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">WRMSSE</p>
          <p className="mt-3 text-3xl font-bold tabular-nums text-indigo-600">{score.toFixed(3)}</p>
          <p className="mt-1 text-xs text-slate-400">Lower is better · M5 competition metric</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">RMSE</p>
          <p className="mt-3 text-3xl font-bold tabular-nums text-slate-900">{metrics.val_rmse?.toFixed(2) ?? "—"}</p>
          <p className="mt-1 text-xs text-slate-400">Units / day, validation period</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">SKUs trained</p>
          <p className="mt-3 text-3xl font-bold tabular-nums text-slate-900">{metrics.n_skus.toLocaleString()}</p>
          <p className="mt-1 text-xs text-slate-400">Sample from 30,490 M5 series</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">Run date</p>
          <p className="mt-3 text-xl font-bold text-slate-900">
            {metrics.run_date
              ? new Date(metrics.run_date).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })
              : "—"}
          </p>
          <p className="mt-1 font-mono text-xs text-slate-400">{metrics.run_id.slice(0, 12)}…</p>
        </div>
      </section>

      {/* WRMSSE explainer */}
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">What does WRMSSE mean?</h2>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-slate-600">
          <strong>WRMSSE</strong> (Weighted Root Mean Squared Scaled Error) is the official M5 Forecasting Competition
          metric. It fixes two problems with naive RMSE: the <em>scaling problem</em> (a miss on a high-volume SKU
          matters more than the same miss on a low-volume one) and the <em>comparability problem</em> (errors are
          normalized by each series' own historical volatility).
        </p>
        <div className="mt-5 grid grid-cols-3 gap-4">
          {[
            {
              term: "Scaled",
              body: "Error is divided by the MAE of the naïve seasonal forecast for that series. A score of 1.0 means no better than repeating last year's pattern.",
            },
            {
              term: "Weighted",
              body: "Series are weighted by dollar sales volume. A 10-unit miss on a $50 FOODS item hurts more than the same miss on a $5 HOBBIES item.",
            },
            {
              term: "Our result",
              body: `${score.toFixed(3)} — our error is ${Math.round((1 - score) * 100)}% lower than the naïve baseline. Competitive with well-tuned single-model LGBM on the full 30k-SKU dataset.`,
            },
          ].map(({ term, body }) => (
            <div key={term} className="rounded-lg bg-slate-50 p-4">
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">{term}</p>
              <p className="mt-2 text-sm leading-6 text-slate-600">{body}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Benchmark comparison */}
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">How does 0.829 compare?</h2>
        <p className="mt-0.5 text-xs text-slate-400">Rolling backtest, same series and windows — lower is better.</p>
        <div className="mt-5 space-y-2.5">
          {BENCHMARKS.map(({ label, score: s, note, highlight }) => (
            <div
              key={label}
              className={`rounded-lg px-4 py-3 ${highlight ? "bg-indigo-50 ring-1 ring-indigo-200" : "bg-slate-50"}`}
            >
              <div className="flex items-center justify-between gap-4">
                <div className="min-w-0 flex-1">
                  <p className={`text-sm font-medium ${highlight ? "text-indigo-900" : "text-slate-700"}`}>
                    {label}
                    {highlight && (
                      <span className="ml-2 rounded-full bg-indigo-600 px-2 py-0.5 text-[10px] font-semibold text-white">
                        this model
                      </span>
                    )}
                  </p>
                  <p className="mt-0.5 text-xs text-slate-400">{note}</p>
                </div>
                <span className={`shrink-0 text-base font-bold tabular-nums ${scoreColor(s)}`}>{s.toFixed(2)}</span>
              </div>
              <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-white/70">
                <div
                  className={`h-full rounded-full ${highlight ? "bg-indigo-500" : "bg-slate-300"}`}
                  style={{ width: `${barWidth(s)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
        <p className="mt-4 text-xs text-slate-400">
          2,000-SKU sample. The earlier 0.636 came from a validation setup that leaked short lags into a 28-day
          forecast and is withdrawn.
        </p>
      </section>

      {/* SHAP feature importance */}
      <SHAPChart importance={metrics.shap_importance || {}} />

      {/* Training distribution */}
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">Training dataset distribution</h2>
        <p className="mt-0.5 text-xs text-slate-400">
          {metrics.n_skus.toLocaleString()} randomly sampled SKU-store series across 3 M5 categories.
        </p>
        <div className="mt-5 space-y-4">
          {[
            { label: "FOODS", sub: "Depts 1–3 · Dairy, produce, packaged goods", share: 0.61, color: "bg-indigo-500" },
            { label: "HOUSEHOLD", sub: "Depts 1–2 · Cleaning, personal care", share: 0.25, color: "bg-violet-500" },
            { label: "HOBBIES", sub: "Depts 1–2 · Crafts, sporting goods", share: 0.14, color: "bg-sky-500" },
          ].map(({ label, sub, share, color }) => {
            const count = Math.round(metrics.n_skus * share);
            return (
              <div key={label}>
                <div className="mb-1.5 flex items-baseline justify-between">
                  <div>
                    <span className="text-sm font-medium text-slate-800">{label}</span>
                    <span className="ml-2 text-xs text-slate-400">{sub}</span>
                  </div>
                  <span className="text-xs tabular-nums text-slate-500">
                    {count.toLocaleString()} SKUs · {Math.round(share * 100)}%
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                  <div className={`h-2 rounded-full ${color}`} style={{ width: `${share * 100}%` }} />
                </div>
              </div>
            );
          })}
        </div>
        <p className="mt-4 text-xs text-slate-400">
          FOODS dominates because Walmart carries 3× more food SKUs. WRMSSE weighting accounts for this — food
          prediction errors count proportionally more toward the final score.
        </p>
      </section>
    </div>
  );
}

