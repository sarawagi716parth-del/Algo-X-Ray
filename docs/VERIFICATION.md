# Algo X-Ray — Verification Report

**Team:** `fantastic_four`  
**Generated:** 2026-12-23 IST (`2026-12-22T18:47Z`)  
**Workspace:** `D:\Algo-X-Ray`  
**Live Deployment:** https://algo-x-ray-production.up.railway.app  
**Runtime:** Windows 11, Python `3.15.2` (`.venv`), Node.js `v24.22.3`, Chromium (Playwright)

---

## 1. Automated & Live Tests Executed

| Check / Command | Outcome | Scope & Notes |
| --- | --- | --- |
| `npm --prefix frontend run build` | **PASS** | `tsc -b && vite build` clean in `664 ms` (`dist/assets/index-DE-lYK56.js` `269.81 kB`, CSS `12.01 kB`) |
| `.\.venv\Scripts\python.exe scripts/warm_history.py` | **PASS** | Cached `india-2025-10-10-2000utc` (`121/121` 1m bars), `2,161` 1h bars (90d), `10` worst stress days, `stress-2026-12-05-1000utc` (`121` bars) |
| `.\.venv\Scripts\python.exe scripts/train_classifier.py` | **PASS** | `HistGradientBoostingClassifier` (`seed=42`) trained on `45,360` samples (`2026-09-23`–`2026-11-25`), tested on `16,400` held-out samples (`2026-11-25`–`2026-12-22`): macro-F1 **`0.9846`**, accuracy **`97.63%`**, `389` misclassified, LogReg `0.7177`, Majority `0.1526`; train `11.36 s`, vectorized inference `0.0047 ms/sample`, peak RAM `35.51 MB` |
| `.\.venv\Scripts\python.exe -m pytest -q` | **30 PASSED** | 1 warning (`StarletteDeprecationWarning`), `22.85s` — includes deterministic unit/API/guard/isolation/ML/ES99/reliability tests, live Delta India integration, and Playwright Chromium desktop (`1366×768`, `1920×1080`) & mobile (`390×844`, `360×800`) E2E journeys |
| `.\.venv\Scripts\python.exe scripts/doctor.py --live` | **PARTIAL (IP Allowlist)** | Frontend dist, Public India feed (`BTCUSD=45256.44`, `ETHUSD=1471.70`, `613` BTC / `295` ETH opts), Historical cache (`121/121`), UTC clock (`+0.91s` skew), and Testnet probe (`BTCUSD=45257.14`) all **PASS**; India read-only key returned `HTTP 401 ip_not_whitelisted_for_api_key` |

---

## 2. ML Metric Reconciliation Across Runs
All three runs use identical code (`HistGradientBoostingClassifier`, `random_state=42`, rule-generated labels, chronological split + held-out parameter families). Small metric differences come purely from the rolling 90-day hourly Delta India window shifting over time:
- **Local (17 Dec `07:47Z`):** `2026-09-18`–`2026-12-17` → macro-F1 `0.9856`, accuracy `97.75%`, `369` misclassified, LogReg `0.7202`.
- **Railway Build (17 Dec `12:48Z`):** `2026-09-18`–`2026-12-17` (+5h shift) → macro-F1 `0.9854`, accuracy `97.75%`, LogReg `0.7170`.
- **Local Regenerated (22 Dec `18:47Z`):** `2026-09-23`–`2026-12-22` → macro-F1 `0.9846`, accuracy `97.63%`, `389` misclassified, LogReg `0.7177`.

---

## 3. Known Limitations & Remaining Manual Steps
- **Railway Authentication (`DELTA_INDIA_API_*`):** Not yet configured in Railway Variables (displays `Public data only`). If configured with an IP-restricted key, Railway's dynamic outbound IPs will trigger `HTTP 401 ip_not_whitelisted_for_api_key`.
- **Reference Strategies:** Transparent scenario rules only; no real Marketplace subscriber portfolios or exchange write orders (`exchange_orders_sent = 0`).
