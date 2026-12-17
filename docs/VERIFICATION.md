# Algo X-Ray — Verification Report

**Generated:** 2026-12-17 13:21 IST (`2026-12-17T07:51Z`)  
**Workspace:** `D:\Algo-X-Ray`  
**Runtime:** Windows 11, Python 3.15.2 (`.venv`), Node.js v24.22.3, Chromium 160 (Playwright)

---

## 1. Automated & Live Tests Executed

| Check / Command | Outcome | Scope & Notes |
| --- | --- | --- |
| `npm --prefix frontend run build` | **PASS** | `tsc -b && vite build` clean in 652 ms (`dist/assets/index-B0D8J8EO.js` 246.5 kB, CSS 7.4 kB, zero CDN assets) |
| `.\.venv\Scripts\python.exe scripts/warm_history.py` | **PASS** | Cached `india-2025-10-10-2000utc` (121/121 1m `MARK:BTCUSD`/`MARK:ETHUSD` bars), 2,161 1h bars (90d), 10 worst stress days, and `stress-2026-12-05-1000utc` (121 bars) |
| `.\.venv\Scripts\python.exe scripts/train_classifier.py` | **PASS** | Trained `HistGradientBoostingClassifier` on 45,360 samples (`2026-09-18`–`2026-11-20`), evaluated on 16,400 held-out samples (`2026-11-20`–`2026-12-17`, held-out parameter families): macro-F1 `0.9856` vs LogisticRegression `0.7202` and Majority `0.1526`; train `12.86 s`, inference `0.0049 ms/sample`, peak RAM `35.65 MB` |
| `.\.venv\Scripts\python.exe -m pytest -q` | **23 PASSED** | 21 offline unit/API/ML/ES99 tests + 1 live Delta India E2E test + 1 live Playwright Chromium desktop (`1366×768`) & mobile (`390×844`, `360×800`) journey (`0` console errors, `0` page errors, `0` horizontal overflow) |
| `.\.venv\Scripts\python.exe scripts/doctor.py --public` | **PASS** | Verified `frontend/dist`, live Delta India quotes (`BTCUSD`, `ETHUSD`, 760 BTC + 330 ETH options), 121/121 Oct 10 bars, and isolated testnet probe; India key cleanly shown `PENDING` |

---

## 2. Measured Live Performance & Data Provenance
- **Live Production Quotes (`https://api.india.delta.exchange`):** `BTCUSD $45,272.43`, `ETHUSD $1,408.46`, `wss://public-socket.india.delta.exchange` (`mark_price`) + 5s REST failover.
- **Latency on Laptop:** Warm `run_analysis` (including 7 live legs, Black-76 replay, 10-day overlap, GBDT inference, and 2,000-path ES99) measured `47.76 ms` (target `< 1000 ms`); `run_comparison_on_record` (swaps + ₹1,000 grid) measured `40.47 ms` (target `< 3000 ms`).
- **Isolated Testnet Probe (`https://cdn-ind.testnet.deltaex.org`):** `BTCUSD` live mark read succeeded; isolated 12-lot BTC Trend test evaluation returned `BLOCKED` (`₹4,617.77` modelled loss vs `₹4,000` test budget, `exchange_orders_sent = 0`).

---

## 3. Known Limitations & Pending Manual Checks
- **Team Read-Only Key (`--live`):** Pending local `.env` entry of `DELTA_INDIA_API_KEY` and `DELTA_INDIA_API_SECRET` by the team; unit/HMAC/401/redaction tests verified via `MockTransport`.
- **Cloudflare Tunnel & External Phone Walkthrough:** Pending launching `cloudflared tunnel --url http://127.0.0.1:8000`, setting `XRAY_PUBLIC_ORIGIN`, and testing from an external mobile device over HTTPS.
- **GitHub Publication:** Intentionally not performed; awaiting explicit user instruction.
