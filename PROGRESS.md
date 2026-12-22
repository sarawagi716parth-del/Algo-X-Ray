# Algo X-Ray — Implementation Progress

**Team:** `fantastic_four`  
**Live Deployment:** https://algo-x-ray-production.up.railway.app  
**Status:** Public Review Preparation Complete (Synced to `main`; Railway deployed)  
**Last Updated:** 2026-12-23 IST  
**Workspace:** `D:\Algo-X-Ray`

---

## Completed Tasks
- [x] **Iteration 1 (Core Prototype):** Read-only Delta India REST + WebSocket (`mark_price`) feed, Black-76 pricing (`r=0`, `365d/yr`), 5 reference strategies (A–E), shared-clock crash replay (`india-2025-10-10-2000utc` + `stress-2026-12-05-1000utc`), ₹1,000-grid comparison/resizing, server-side Order Guard + SQLite paper queue (`exchange_orders_sent = 0`), isolated testnet probe.
- [x] **Iteration 2 (Validation & UI Refinement):** Dedicated **AI & ML Validation** and **Monte Carlo & ES99** Evidence tabs, reliability test suite ([test_phase3_reliability.py](file:///D:/Algo-X-Ray/tests/test_phase3_reliability.py)), explicit 5m historical fallback, fintech light theme UI, desktop & mobile responsiveness.
- [x] **Railway Deployment Fix (`fccc25d`, `7161972`):** `scripts/start.py` binds `0.0.0.0:$PORT` on Railway (`workers=1, reload=False`) and derives `XRAY_PUBLIC_ORIGIN` from `RAILWAY_PUBLIC_DOMAIN`; multi-stage `Dockerfile` (`node:22-slim` → `python:3.15-slim`) builds & verifies `frontend/dist`, installs `requirements.txt`, runs `warm_history.py` and `train_classifier.py`.
- [x] **Public Review Preparation (23 Dec 2026):**
  - Created local backup branches (`backup/pre-review-prep-20261223`, `backup/pre-review-prep-railway-20261223`) before making edits.
  - Added `AuthState.VERIFYING`, concurrent startup (`collector.refresh_once()` + `refresh_auth_and_testnet()`), `/api/health` endpoint, Railway `healthcheckPath = "/api/health"`, and clear 5-state UI pills (**Auth: Verified**, **Public data only**, **Auth: Failed**, **Auth: Verifying…**, **Market data unavailable**).
  - Replaced hardcoded ML counts (`369` misclassified rows, `16,400` samples) in `EvidenceDrawer.tsx` with dynamic counts from `ml_model_report`.
  - Moved `make_fixture_hourly_bars` into shared `tests/conftest.py`, isolated offline browser E2E tests from local `.env`, extended live server startup wait budget to 36s, and added 1 bounded retry for transient `>10s` cross-leg Delta REST sweep skew in `test_live_delta.py`.
  - Regenerated 90-day history & ML benchmarks (`macro_f1 = 0.9846`, reconciling prior `0.9856` vs Railway `0.9854` as rolling 90d window shift).
  - Updated `README.md`, `README.pdf` (2 A4 pages), `PROGRESS.md`, `DECISIONS.md`, and `docs/*` (team `fantastic_four`, Railway link, Python 3.12+, Node 22+, Playwright, disclosures).

## Verified Root Cause — "Key: Pending"
- **Railway:** `DELTA_INDIA_API_KEY` and `DELTA_INDIA_API_SECRET` are **not set** in Railway Variables (`configured: false`, `state: pending_key`), so Railway accurately runs in **Public data only** mode.
- **Local `.env`:** Credentials are configured locally, UTC clock skew is `+0.91s` (`PASS`), and Delta India returned **`HTTP 401 ip_not_whitelisted_for_api_key`**. Updating the read-only key's IP allowlist (or omitting IP restriction on a read-only key) is required before Railway or local auth checks can show `Auth: Verified`.

## Test Results (23 Dec 2026)
- `npm --prefix frontend run build`: **PASS** (`664 ms`, `dist/assets/index-DE-lYK56.js` `269.81 kB`).
- `.\.venv\Scripts\python.exe -m pytest -q`: **30 passed, 0 failed, 1 warning** (`22.85s`).
- `.\.venv\Scripts\python.exe scripts/warm_history.py`: **PASS** (`121` Oct 10 bars, `2,161` hourly bars, `10` stress days, `121` alt bars).
- `.\.venv\Scripts\python.exe scripts/train_classifier.py`: **PASS** (`macro_f1 = 0.9846`, `accuracy = 0.9763`, `389 / 16,400` misclassified, `train = 11.36 s`).
- `.\.venv\Scripts\python.exe scripts/doctor.py --live`: **FAIL (expected — IP allowlist)**: Frontend, Public India feed, Historical cache, UTC clock (`+0.91s`), and Testnet probe all **PASS**; India read-only key returned `HTTP 401 ip_not_whitelisted_for_api_key`.
