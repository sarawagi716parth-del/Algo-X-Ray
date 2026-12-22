# Algo X-Ray — See the Crash Before You Subscribe

**Team:** `fantastic_four` · **Delta Exchange India × IIT Bombay Techfest Algo Trading Innovation Challenge 2026**  
**Live Deployment (Railway):** https://algo-x-ray-production.up.railway.app · **GitHub:** https://github.com/sarawagi716parth-del/Algo-X-Ray  
*Product question:* *"If I add this strategy and the market crashes, how much could all my strategies lose together? Would I cross my ₹ limit even with stops?"*

## Problem & User Journey
Traders adding an algo strategy see isolated tags and per-strategy stop percentages, not whether multiple bots share the same short-volatility exposure on a sudden crash. **Algo X-Ray** lets users evaluate a proposed subscription before adding it:
1. **Build plan:** Enter total capital (`₹2,00,000`), max loss budget (`₹30,000` default / editable), existing sleeves (**A** + **B** at `₹66,000` each), and candidate (**C** at `₹66,000`, `20%` stops, `₹2,000` idle). Simple nominal stop sum (`₹39,600`) ignores shared timing and gap/drag.
2. **Detect hidden overlap:** Live Delta India marks and Black-76 repricing (±5% underlying, +10 vol pts) reveal that differently labelled strategies (**BTC Premium**, **ETH Range**, **Hybrid**) all lose when volatility spikes and prices move sharply.
3. **Replay verified shock:** Replay **10 Oct 2025 (20:00–22:00 UTC / 11 Oct 01:30–03:30 IST)** on one shared clock, contrasting **No stop**, **Ideal stop**, and **Stressed exit** against `-Budget`.
4. **Compare & resize:** Evaluate equal-capital swaps and ₹1,000-grid resizing on the identical pinned snapshot.
5. **Enforce entry guard:** Approve a 15-minute rule that blocks over-budget candidate paper entries server-side before the local paper queue (`exchange_orders_sent = 0`).

## Five Reference Strategies (Transparent Scenario Rules)
| ID | Reference strategy | Rule at live snapshot | Exposure budget per leg | Why included |
| --- | --- | --- | --- | --- |
| **A** | BTC Premium | Sell BTC call & put at common strike nearest perpetual mark | `2×` call, `2×` put | Short ATM straddle |
| **B** | ETH Range | Sell ETH put (~97% mark) & call (~103% mark) | `2×` put, `2×` call | Cross-asset short vol |
| **C** | Hybrid | Sell BTC put (~96%) & call (~104%) + `0.25×` long BTC perp | `2×` options, `0.25×` perp | Mixed tag hiding short convexity |
| **D** | BTC Trend | `1×` BTC perp: long if 12h mean ≥ 48h mean (1h closes), else short | `1×` perpetual | Directional rule (gain/loss varies) |
| **E** | ETH Downside | Buy ETH put nearest 98% of mark | `1×` long put | Positive convexity / premium decay |

## Measured Same-Capital Comparison (Verified Live Snapshot · 17 Dec 2026)
Real Delta India quotes (`BTCUSD $45,272.43`, `ETHUSD $1,408.46`, 2–7d live options) replayed on **10 Oct 2025 (121 1m bars, `MARK:BTCUSD`/`MARK:ETHUSD`)** with `₹85/USD`, `+20` max vol-pt IV stress, peak stops (`20%`), `0`-bar delay, `2%` drag:

| Plan (`₹2,00,000` capital · `₹30,000` limit) | Allocated / Idle | Stressed Loss | Marginal vs A+B | Budget Excess | Riskometer |
| --- | --- | --- | --- | --- | --- |
| Existing **A + B** (before candidate) | `₹1,32,000 / ₹68,000` | `₹20,816.11` | — | `₹0` (`₹9,183.89` headroom) | Elevated |
| **A + B + C (Hybrid)** (proposed) | `₹1,98,000 / ₹2,000` | `₹30,733.24` | `+₹9,917.13` | `₹733.24` (BREACH) | Very high |
| **A + B + D (BTC Trend)** (equal swap) | `₹1,98,000 / ₹2,000` | `₹13,717.82` | `−₹7,098.29` | `₹0` (`₹16,282.18` headroom) | Moderate |
| **A + B + E (ETH Downside)** (equal swap) | `₹1,98,000 / ₹2,000` | `₹14,238.37` | `−₹6,577.74` | `₹0` (`₹15,761.63` headroom) | Moderate |

*(Market-dependent figures change with live quotes.)* **Effective count (worst-10 90d stress days):** `1.038` of `3` for A+B+C. **Pilot hypothesis (untested):** randomize Marketplace cards vs. cards + Algo X-Ray in a no-money study holding capital fixed.

## Key Disclosures & Limitations
- The five strategies are **transparent reference strategies**; the prototype does **not** access real Marketplace subscriber portfolios.
- Market quotes and historical price paths come from **Delta Exchange India**; option volatility shocks, stop fills, and execution drag are **modelled** (*actual losses can exceed scenarios*).
- The ML classifier **classifies exposure only and remains observational**; **deterministic calculations govern the entry guard**.
- **Real exchange orders are permanently disabled** (`exchange_orders_sent = 0`); business impact remains a **hypothesis requiring validation**.

<!-- PAGE BREAK -->

## Prerequisites & Local Setup
**Prerequisites:** Python **3.12+** *(pinned `numpy==2.5.5`, `scipy==1.18.1`, `scikit-learn==1.10.0` require Python ≥ 3.12; verified locally on Python `3.15.2`)*, **Node.js 22+ & npm** *(Vite 6)*, and Playwright Chromium for E2E/PDF rendering.
```powershell
py -3.15 scripts/bootstrap.py                         # Create .venv, install pinned deps, build Vite UI
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe scripts/warm_history.py    # Cache 90d Delta India hourly + crash bars
.\.venv\Scripts\python.exe scripts/train_classifier.py # Train GBDT exposure model on warmed history
.\.venv\Scripts\python.exe scripts/doctor.py --public
.\.venv\Scripts\python.exe -m pytest -q               # Offline + live Delta + Playwright E2E tests
.\.venv\Scripts\python.exe scripts/start.py           # Serve http://127.0.0.1:8000 (1 worker)
```
**Optional Read-Only Delta India Key (`GET /v2/wallet/balances`, trading disabled):** Copy `.env.example` to `.env`, set `DELTA_INDIA_API_KEY` and `DELTA_INDIA_API_SECRET` (never commit `.env`), and run `.\.venv\Scripts\python.exe scripts/doctor.py --live`. The UI distinguishes **Auth: Verified**, **Public data only**, **Auth: Failed**, **Auth: Verifying…**, and **Market data unavailable**.

## Railway Deployment Configuration (Live)
- **Production URL:** https://algo-x-ray-production.up.railway.app (single persistent container, **no** Vercel serverless split).
- **`Dockerfile` & `railway.toml`:** Multi-stage build (`node:22-slim` builds `frontend/dist`, verified; `python:3.15-slim` installs `requirements.txt`, runs `warm_history.py` and `train_classifier.py`, starts `python scripts/start.py`). Health check: `GET /api/health` (`healthcheckTimeout = 120`).
- **`scripts/start.py`:** Detects Railway env vars, binds `0.0.0.0:$PORT` (`workers=1, reload=False`), and derives `XRAY_PUBLIC_ORIGIN` from `RAILWAY_PUBLIC_DOMAIN` when unset. Set a fixed `XRAY_SESSION_SECRET` in Railway Variables.
- **API Status (Verified 23 Dec 2026):** Public Delta India REST + WebSocket (`mark_price`) is **LIVE** (`live_ws`, BTC/ETH marks + ~908 options). Read-only auth on Railway shows **Public data only** (`DELTA_INDIA_API_*` unset in Railway Variables). Local `.env` key test returned `HTTP 401 ip_not_whitelisted_for_api_key` — IP allowlist must include the outgoing IP (or omit IP restriction on a read-only key) before Railway auth can verify.

## Architecture, ML Benchmarks & Verification
- **Delta Read-Only Client & API:** Allowlisted `GET`-only `httpx` client (`api.india.delta.exchange` + isolated testnet probe `cdn-ind.testnet.deltaex.org`) and `wss://public-socket.india.delta.exchange`. Endpoints: `/api/health`, `/api/status`, `/api/bootstrap`, `/api/analyze`, `/api/compare`, `/api/es99`, `/api/guard/*`, `/api/paper/attempt`, `/api/reset`. Cookies (`HttpOnly`, `SameSite=Lax`, `Secure` on HTTPS), CSRF, strict origin validation, `/docs` disabled.
- **Pricing & Order Gate:** Black-76 (`r = 0`, `365d/yr`), Brentq IV solver, exact paise math, `₹85/USD`. `POST /api/paper/attempt` recomputes under a session lock and blocks breaches (`PAUSED_BREACH`) or stale feeds; `exchange_orders_sent = 0` always.
- **ML Benchmark Reconciliation (Rolling 90d Window, `HistGradientBoostingClassifier`, `seed=42`, rule-generated labels, held-out dates & parameter families):**
  | Run / Trained UTC | 90d Window (Train → Test) | Macro F1 | Accuracy | Misclassified | LogReg F1 |
  | --- | --- | --- | --- | --- | --- |
  | Local (17 Dec `07:47Z`) | `2026-09-18` → `2026-12-17` | `0.9856` | `97.75%` | `369 / 16,400` | `0.7202` |
  | Railway (17 Dec `12:48Z`) | `2026-09-18` → `2026-12-17` (+5h) | `0.9854` | `97.75%` | — | `0.7170` |
  | Local Regen (22 Dec `18:47Z`) | `2026-09-23` → `2026-12-22` | `0.9846` | `97.63%` | `389 / 16,400` | `0.7177` |
  *(Differences arise naturally from Docker build-time warmup shifting the rolling 90-day hourly Delta India window; `train ≈ 11.4–15.5 s`, vectorized inference `0.0047–0.0087 ms/sample`, peak RAM `35.5–35.7 MB`. Majority baseline `0.1526`.)*
- **Tests:** **`30 passed, 0 failed, 1 warning`** in `22.85s` (`pytest -q`: offline engine/API/guard/isolation/ML/ES99/reliability tests + live Delta India integration + Playwright Chromium desktop `1366×768`/`1920×1080` & mobile `390×844`/`360×800`). Regenerate PDF: `.\.venv\Scripts\python.exe scripts/render_readme.py`.
