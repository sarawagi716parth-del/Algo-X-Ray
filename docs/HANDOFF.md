# Algo X-Ray — Team Handoff & Deployment Guide

**Team:** `fantastic_four`  
**Live Deployment:** https://algo-x-ray-production.up.railway.app  
**GitHub Repository:** https://github.com/sarawagi716parth-del/Algo-X-Ray  
**Local URL:** `http://127.0.0.1:8000`

---

## 1. Local Setup (Python 3.12+ & Node.js 22+)
Pinned `numpy==2.5.5`, `scipy==1.18.1`, and `scikit-learn==1.10.0` require **Python 3.12+** (verified on Python `3.15.2`).
```powershell
py -3.15 scripts/bootstrap.py
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe scripts/warm_history.py
.\.venv\Scripts\python.exe scripts/train_classifier.py
.\.venv\Scripts\python.exe scripts/doctor.py --public
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/start.py
```
*(macOS/Linux: replace `py -3.15` with `python3` and `.\.venv\Scripts\python.exe` with `./.venv/bin/python`.)*

---

## 2. Production Deployment (Railway)
Algo X-Ray runs as a single persistent Docker container on Railway (serving both the compiled Vite UI and FastAPI backend + background Delta WebSocket + SQLite paper queue + ML/ES99 from one origin).
- **`Dockerfile`:** Multi-stage `node:22-slim` (runs `npm ci && npm run build`) → `python:3.15-slim` (installs `requirements.txt`, warms `data_cache/history/` via `scripts/warm_history.py`, trains `data_cache/models/exposure_gbdt.joblib` via `scripts/train_classifier.py`).
- **`railway.toml`:** `builder = "DOCKERFILE"`, `startCommand = "python scripts/start.py"`, `healthcheckPath = "/api/health"`, `healthcheckTimeout = 120`.
- **`scripts/start.py`:** Automatically detects Railway env vars, binds `0.0.0.0:$PORT` (`workers=1, reload=False`), and derives `XRAY_PUBLIC_ORIGIN` from `RAILWAY_PUBLIC_DOMAIN` when unset.

### Required & Optional Railway Variables
- `XRAY_SESSION_SECRET`: Fixed random 64-hex secret (keeps HMAC cookies valid across container restarts).
- `XRAY_PUBLIC_ORIGIN` *(optional)*: Only needed if using a custom domain instead of `*.up.railway.app`.
- `DELTA_INDIA_API_KEY` & `DELTA_INDIA_API_SECRET` *(optional)*: Dedicated **Read Data** key with **trading disabled**. Leave **unset** if you want clean public-data-only mode, because Railway uses dynamic outbound IPs — an IP-allowlisted key will fail with `HTTP 401 ip_not_whitelisted_for_api_key` and block Order Guard arming (`409`).
- Recommended container RAM: **1 GB+**.

---

## 3. Verifying Read-Only Delta India Credentials Locally
1. Copy `.env.example` to `.env` if absent.
2. Fill `DELTA_INDIA_API_KEY` and `DELTA_INDIA_API_SECRET` in `.env` (never commit `.env`).
3. Run `.\.venv\Scripts\python.exe scripts/doctor.py --live` (`GET /v2/wallet/balances`, balances discarded in memory).
4. Note: If you see `HTTP 401 ip_not_whitelisted_for_api_key`, update the key's IP allowlist in Delta Exchange India (`Manage API Keys`) or use a read-only key without IP restriction.

---

## 4. Regenerating README.pdf
```powershell
.\.venv\Scripts\python.exe scripts/render_readme.py
```
Verifies an exact 2-page A4 `README.pdf`.
