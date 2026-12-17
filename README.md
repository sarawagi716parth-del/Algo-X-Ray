# Algo X-Ray — See the Crash Before You Subscribe

**Delta Exchange India × IIT Bombay Techfest · Algo Trading Innovation Challenge · 17–18 Dec 2026**  
*Product question:* *"If I add this strategy and the market crashes, how much could all my strategies lose together? Would I cross my ₹ limit even with stops?"*

## Problem & Round 1 User Journey
Traders adding an algo strategy see isolated tags and per-strategy stop percentages, not whether multiple bots share the same short-volatility exposure on a sudden crash. **Algo X-Ray** lets Priya evaluate a proposed subscription before adding it:
1. **Build plan:** Enter total capital (`₹2,00,000`), max loss tolerance (`₹30,000`), existing sleeves (**A** + **B** at `₹66,000` each), and candidate (**C** at `₹66,000`, `20%` stops, `₹2,000` idle). Simple nominal stop sum (`₹39,600`) ignores shared timing and gap/drag.
2. **Detect hidden overlap:** Live Delta India marks and Black-76 repricing (±5% underlying, +10 vol pts) reveal that differently labelled strategies (**BTC Premium**, **ETH Range**, and **Hybrid**) all lose when volatility spikes and prices move sharply.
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

## Measured Same-Capital Comparison (Observed Live Run · 17 Dec 2026, 13:21 IST)
Measured on real Delta India quotes (`BTCUSD $45,272.43`, `ETHUSD $1,408.46`, 2–7d live options) replayed across **10 Oct 2025 (121 1m bars, `MARK:BTCUSD`/`MARK:ETHUSD`)** with `₹85/USD`, `+20` max vol-pt IV stress, peak stops (`20%`), `0`-bar delay, `2%` drag:

| Plan (`₹2,00,000` capital · `₹30,000` limit) | Allocated / Idle | Stressed Loss | Marginal vs A+B | Budget Excess | Riskometer |
| --- | --- | --- | --- | --- | --- |
| Existing **A + B** (before candidate) | `₹1,32,000 / ₹68,000` | `₹20,816.11` | — | `₹0` (`₹9,183.89` headroom) | Elevated |
| **A + B + C (Hybrid)** (proposed) | `₹1,98,000 / ₹2,000` | `₹30,733.24` | `+₹9,917.13` | `₹733.24` (BREACH) | Very high |
| **A + B + D (BTC Trend)** (equal swap) | `₹1,98,000 / ₹2,000` | `₹13,717.82` | `−₹7,098.29` | `₹0` (`₹16,282.18` headroom) | Moderate |
| **A + B + E (ETH Downside)** (equal swap) | `₹1,98,000 / ₹2,000` | `₹14,238.37` | `−₹6,577.74` | `₹0` (`₹15,761.63` headroom) | Moderate |

- **Effective strategy count (worst-10 90d stress days):** `1.038` of `3` for A+B+C. **Resize C on ₹1,000 grid:** max within budget `₹61,000` (`₹5,000` cash freed). **2,000-path block-bootstrap ES99 (exploratory):** `₹28,553.35`.

## Value for Delta Exchange & Pilot Hypothesis
Pre-subscription risk checks beside *Subscribe* prevent concentrated short-vol blowups while keeping capital invested (`₹1,98,000` retained in A+B+D, budget excess reduced by `₹733.24`, blocked entry verified). **Pilot hypothesis (untested):** randomize Marketplace cards vs. cards + Algo X-Ray in a no-money study holding capital and nominal stops fixed, tracking budget breaches and lower-overlap retention.

<!-- PAGE BREAK -->

## Setup & Commands (Works Without Keys; Enter Read-Only Keys Later)
```powershell
py -3.11 scripts/bootstrap.py                  # Create .venv, install pinned deps, build Vite UI
.\.venv\Scripts\python.exe scripts/doctor.py --public
.\.venv\Scripts\python.exe scripts/warm_history.py
.\.venv\Scripts\python.exe -m pytest -q        # Offline + live Delta + Playwright browser tests
.\.venv\Scripts\python.exe scripts/start.py    # Serve http://127.0.0.1:8000 (1 worker)
```
**With team read-only India key (trading disabled):** Copy `.env.example` to `.env`, set `DELTA_INDIA_API_KEY` and `DELTA_INDIA_API_SECRET` locally, run `.\.venv\Scripts\python.exe scripts/doctor.py --live` (`GET /v2/wallet/balances`, private payload discarded in memory), and restart `scripts/start.py`.  
**Public tunnel:** Start `cloudflared tunnel --url http://127.0.0.1:8000`, set `XRAY_PUBLIC_ORIGIN` in `.env`, restart `scripts/start.py`, and verify on a mobile device. **Team key / tunnel verification:** *Pending local key entry & venue tunnel.*

## Architecture, APIs & Valuation Model
- **Delta Read-Only Integration:** Allowlisted `GET`-only `httpx` client (`https://api.india.delta.exchange` `/v2/products`, `/v2/tickers`, `/v2/history/candles`, `/v2/wallet/balances`) + `wss://public-socket.india.delta.exchange` (`mark_price` channel with 5s REST failover). Isolated testnet probe (`https://cdn-ind.testnet.deltaex.org`) evaluates a separate 12-lot BTC Trend check (`tn_snap`, `BLOCKED` at `₹4,617.77` vs `₹4,000` test budget).
- **Local API:** `/api/status`, `/api/bootstrap`, `/api/analyze`, `/api/compare`, `/api/es99`, `/api/guard/approve`, `/api/guard`, `/api/guard/revoke`, `/api/paper/attempt`, `/api/reset`. HttpOnly/SameSite cookies, CSRF tokens, strict origin checks, `/docs` & `/openapi.json` disabled.
- **Pricing & AI:** Black-76 (`r = 0`, `365d/yr`), Brentq IV solver, exact paise comparisons, `₹85/USD` conversion. Live deterministic repricing & rules govern the gate. An observational `scikit-learn` `HistGradientBoostingClassifier` (trained chronologically on 90d Delta states with held-out parameter families: macro-F1 `0.9856` vs `0.7202` LogisticRegression, `0.0049 ms/sample`, OOD abstention) is shown in Evidence only and never alters order decisions.

## Order-Block Boundary, Tests & Limitations
- **Order Gate:** `POST /api/paper/attempt` recomputes from server-owned fresh quotes under a session lock and blocks breaches (`PAUSED_BREACH`) or stale feeds before SQLite paper queue insertion. One 15-minute approval allows at most one local paper batch; `exchange_orders_sent = 0` always.
- **Verification:** `23 passed` (`19` deterministic unit/API/guard/isolation/transport tests + `2` ML/ES99 tests + `1` live Delta India test + `1` Playwright E2E desktop/mobile journey). Warm analysis `47.8 ms`, comparison `40.5 ms`.
- **Limitations:** Standalone prototype with hypothetical reference rules (no subscriber Marketplace account feed); mark-to-model valuation excludes margin calls, funding, fees, depth, and intra-bar fills; historical option IV shocks are scenario assumptions (`Actual losses can exceed these scenarios`).

**Regenerate PDF & backup after key setup / GitHub handoff:** `.\.venv\Scripts\python.exe scripts/render_readme.py` and `.\.venv\Scripts\python.exe scripts/backup.py`.
