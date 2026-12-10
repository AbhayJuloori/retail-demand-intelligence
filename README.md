# Retail Demand Intelligence

End-to-end inventory forecasting system built on the [M5 Walmart dataset](https://www.kaggle.com/competitions/m5-forecasting-accuracy). Trains a **Prophet + LightGBM ensemble** (LightGBM scores WRMSSE 0.829 in a horizon-safe backtest, 25% below seasonal naive) across 2,000 SKU-store series, runs an inventory engine to compute reorder points and stockout risk, and serves everything through a fully static Next.js dashboard with LLM-generated plain-language insights.

**Live demo:** [abhayjuloori.github.io/retail-demand-intelligence](https://abhayjuloori.github.io/retail-demand-intelligence)

---

## What it does

| Feature | Details |
|---|---|
| **Demand forecasting** | 28-day rolling forecast per SKU using a blended Prophet + LightGBM model (blend not re-validated; see Model performance) |
| **Stockout risk** | Days-to-stockout, reorder point, safety stock, EOQ, computed from forecasted demand |
| **LLM insights** | Plain-English inventory narratives generated via Groq (llama-3.3-70b), runs directly from the browser, no backend required |
| **Model explainability** | SHAP feature importance tracked per training run in MLflow |
| **Static dashboard** | Next.js 15 static export, deployable to GitHub Pages, no server needed for the UI |

---

## Model performance

> **Correction (2026-12).** An earlier version of this README reported **WRMSSE 0.636** and "36% below baseline" for the Prophet + LightGBM ensemble. Those numbers are withdrawn. They came from a setup where some lag and rolling features could see the 28 days being forecast, and from a simplified global-scale WRMSSE. The results below replace them.

`ml/backtest.py` runs a rolling-origin backtest that only uses information available at forecast time:

- **3 origins** (2016-02-29, 2016-03-28, 2016-04-25), each forecasting the next 28 days.
- **2,000 SKU-store series**. Both LightGBM models train on the 730 days before each origin.
- **Horizon-safe features**: every lag and rolling window is shifted by at least 28 days, so no feature uses a value inside the forecast window.
- **Metric**: bottom-level WRMSSE. Each series is scaled by its own in-sample one-step naive error and weighted by its dollar sales in the 28 days before the origin.

| Model | 2016-02-29 | 2016-03-28 | 2016-04-25 | **Mean WRMSSE** |
|---|---|---|---|---|
| Seasonal naive, last week (`snaive_7`) | 1.127 | 1.102 | 1.098 | 1.109 |
| Seasonal naive, last year (`snaive_364`) | 1.195 | 1.157 | 1.175 | 1.176 |
| **LightGBM, horizon-safe features** | **0.856** | **0.802** | **0.831** | **0.829** |
| LightGBM, original (leaky) features | 0.777 | 0.754 | 0.771 | 0.767 |

The horizon-safe LightGBM is **25% below the best naive baseline** (0.829 vs 1.109). The original features score 0.767 under the same metric. That gap of about 7.5% is how much the leak flattered the model; it is not real accuracy. Prophet was not re-run under this protocol, so this README makes no claim that the ensemble beats LightGBM alone. These scores are not comparable to the M5 Kaggle leaderboard, which uses all 30,490 series and 12 aggregation levels.

Reproduce with `python -m ml.backtest` (writes `docs/backtest.json`).

## Budget-constrained ordering

`ml/budget.py` turns the 28-day forecasts into order quantities when the buyer cannot fund every order. Demand per series is modelled as Normal around the forecast, with standard deviation k·√forecast and one dispersion factor (k = 8.99) fitted on the first two backtest origins. It is then tested on the 2016-04-25 window.

The two allocation rules compared:

- **Proportional**: scale every unconstrained order down by the same fraction.
- **Marginal**: spend each dollar on the unit with the highest expected margin per dollar of cost: price × P(demand > q) / cost.

| Budget (share of unconstrained cost) | Proportional dollar fill | Marginal dollar fill | Extra sales served | Series short (prop / marginal) |
|---|---|---|---|---|
| 50% ($256,026) | 92.1% | **94.9%** | +$6,683 | 153 / 141 |
| 70% | 96.4% | **97.2%** | +$1,974 | 52 / 43 |
| 90% | 98.2% | 98.3% | +$208 | 26 / 25 |

The marginal rule helps most when the budget is tight. At 50% it serves 94.4% of units, against 88.9% for proportional cuts. The unconstrained orders ($512,052 cost, 98.7% dollar fill) leave $350,340 of stock unsold. A single dispersion factor overstocks, which is why the cut barely hurts at 90%.

Caveats: unit cost comes from assumed margins (FOODS 30%, HOUSEHOLD 35%, HOBBIES 40%), because M5 has no costs. Starting stock is zero, and this is one 28-day window. Reproduce with `python -m ml.budget` (writes `docs/budget_orders.json`).

---

## Architecture

```
M5 Walmart Dataset (30,490 SKUs × 5 years of daily sales)
        │
        ▼
┌──────────────────────────────────────────────────────┐
│  Feature Engineering (ml/pipeline.py)                │
│  lag-1/7/14/28/364d · rolling mean/std · SNAP flags  │
│  (ml.train; ml/backtest.py uses lags of 28d+ only)   │
│  calendar events · price momentum · hierarchy cats   │
└──────────────────────────────────────────────────────┘
        │
        ▼
┌────────────────────┐    ┌──────────────────────┐
│  Prophet (per SKU) │    │  LightGBM (global)   │
│  weekly + yearly   │    │  Tweedie loss · all  │
│  seasonality       │    │  SKUs in one model   │
└────────────────────┘    └──────────────────────┘
        │                          │
        └────────────┬─────────────┘
                     │ blended ensemble (learned weights)
                     ▼
        ┌─────────────────────────┐
        │  Inventory Engine       │
        │  ml/inventory.py        │
        │  ROP · safety stock     │
        │  EOQ · stockout days    │
        └─────────────────────────┘
                     │
                     ▼
        ┌─────────────────────────┐
        │  FastAPI backend        │    ◄── optional (dashboard is fully static)
        │  /forecast · /inventory │
        │  /insights · /metrics   │
        └─────────────────────────┘
                     │
                     ▼
        ┌─────────────────────────┐
        │  Next.js 15 dashboard   │
        │  static export →        │
        │  GitHub Pages           │
        └─────────────────────────┘
```

`ml.train` and the API still use the original short lags. At serving time `ml/predict.py` fills lag-1 to lag-14 recursively from Prophet's own forecast, so served forecasts do not read future sales, but that model was trained on actual lags. Its served accuracy is unmeasured: the 0.767 score assumes actual sales in those lags, and the 0.829 score belongs to the horizon-safe model, not this one. Moving serving to the horizon-safe feature set is open work.

---

## Dashboard pages

**Overview**: KPI strip (stockout imminent / at risk / healthy), animated risk distribution bar, filterable inventory table sorted by urgency.

**SKU Explorer**: drill into any SKU for its status header, 4 inventory metrics (current stock, safety stock, ROP, EOQ), 28-day demand forecast chart.

**Insight Feed**: connect a Groq API key (free, runs browser-side) to get 2–3 sentence plain-English narratives for your highest-risk SKUs: what's driving the risk, the specific timing, and the exact order quantity.

**Model Metrics**: WRMSSE explained, benchmark comparison table, SHAP bar chart, training dataset breakdown.

---

## Stack

| Layer | Technology |
|---|---|
| ML: forecasting | Prophet + LightGBM (Tweedie) ensemble; horizon-safe rolling-origin backtest |
| ML: experiment tracking | MLflow |
| ML: explainability | SHAP |
| Feature engineering | pandas, numpy |
| Inventory math | custom (ROP, safety stock, EOQ) |
| API | FastAPI + uvicorn |
| LLM | Groq llama-3.3-70b (browser-direct via CORS) |
| Frontend | Next.js 15, Tailwind CSS, Recharts |
| Deployment | GitHub Pages (frontend), Railway (API) |

---

## Local setup

**Prerequisites:** Python 3.11+, Node 20+, a [Kaggle account](https://www.kaggle.com/) for the dataset.

```bash
git clone https://github.com/AbhayJuloori/retail-demand-intelligence
cd retail-demand-intelligence

# Python environment
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Download M5 data
kaggle competitions download -c m5-forecasting-accuracy -p data/raw/
unzip "data/raw/m5-forecasting-accuracy.zip" -d data/raw/

# Train (500 SKUs ≈ 8 min, 2000 SKUs ≈ 35 min)
python -m ml.train --sku-sample 500

# API server
uvicorn api.main:app --reload

# Frontend (separate terminal)
cd frontend
npm install
npm run dev          # dev server at http://localhost:3000
```

**Environment variables**: copy `.env.example` to `.env`:

```
LLM_PROVIDER=groq          # groq | openai | anthropic | gemini
GROQ_API_KEY=gsk_...
```

The dashboard also supports **Bring Your Own Key**: enter a Groq API key in the Insight Feed UI. It's stored in localStorage only and goes directly from your browser to Groq's API.

---

## API reference

```
GET  /health                    health check + model availability
GET  /metrics                   WRMSSE, RMSE, SHAP importance, run metadata
GET  /forecast/{sku_id}         28-day forecast + inventory state for one SKU
GET  /inventory?limit=N         all SKUs ranked by stockout risk
POST /insights                  LLM narrative for a single SKU
POST /insights/refresh          batch-generate insights for top at-risk SKUs
```

Interactive docs available at `/docs` when the API is running.

---

## Repo structure

```
retail-demand-intelligence/
├── ml/
│   ├── pipeline.py       # feature engineering, train/val split
│   ├── forecasting.py    # Prophet + LightGBM, ensemble utilities
│   ├── inventory.py      # reorder point, safety stock, EOQ
│   ├── predict.py        # inference pipeline
│   └── train.py          # CLI entrypoint
├── api/
│   ├── main.py           # FastAPI routes, inventory cache
│   └── llm_client.py     # provider-agnostic LLM abstraction
├── frontend/
│   ├── src/
│   │   ├── app/          # Next.js app router
│   │   ├── components/   # ForecastChart, SHAPChart, Sidebar
│   │   ├── views/        # Overview, SKUExplorer, InsightsFeed, ModelMetrics
│   │   └── lib/          # types, demo data, static metrics
│   └── next.config.js    # static export config
├── config/
│   └── inventory_params.json   # per-category lead time / service level
├── .github/workflows/
│   └── deploy.yml        # Next.js → GitHub Pages on push to main
├── docker-compose.yml
├── Dockerfile
└── requirements.txt
```

---

## Caveats

- M5 doesn't include real inventory records; starting stock is seeded synthetically from historical sales patterns.
- The backtest WRMSSE is bottom-level only (no 12-level M5 hierarchy) on 2,000 of 30,490 series, so it is not comparable to Kaggle leaderboard scores.
- The dashboard's Prophet + LightGBM blend weights have not been re-checked under the horizon-safe backtest.
- Prophet training is ~1 min per SKU; the 2,000-SKU sample was chosen to keep total training time under an hour.
