# Algo X-Ray — Team Handoff & Submission Guide

**Project Directory:** `D:\Algo-X-Ray`  
**Local URL:** `http://127.0.0.1:8000`  
**Single-Worker Launcher:** `.\.venv\Scripts\python.exe scripts\start.py` (or double-click `start.cmd`)

---

## 1. Local Setup (Already Bootstrapped)
If setting up from scratch on another Windows laptop (Python 3.11+ / Node.js 20+):
```powershell
py -3.11 scripts/bootstrap.py
.\.venv\Scripts\python.exe scripts/doctor.py --public
.\.venv\Scripts\python.exe scripts/warm_history.py
.\.venv\Scripts\python.exe -m pytest -q -m "not live and not browser"
.\.venv\Scripts\python.exe scripts/start.py
```
*(macOS/Linux equivalent: replace `py -3.11` with `python3` and `.\.venv\Scripts\python.exe` with `./.venv/bin/python`.)*

---

## 2. Entering Read-Only Delta India Credentials Later
1. In `D:\Algo-X-Ray`, copy `.env.example` to `.env` **only if `.env` does not exist**:
   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   ```
2. Create a dedicated **Read Data** API key in Delta Exchange India (`Manage API Keys`) with **trading permissions disabled**. Never enter secrets into chat, shell history, screenshots, or Git.
3. Open `.env` in a local text editor and fill in `DELTA_INDIA_API_KEY` and `DELTA_INDIA_API_SECRET` (and optionally separate `DELTA_TESTNET_API_KEY` / `DELTA_TESTNET_API_SECRET` if testing testnet auth).
4. Verify live readiness (requires exit code `0`):
   ```powershell
   .\.venv\Scripts\python.exe scripts/doctor.py --live
   ```
5. Restart `scripts/start.py` so the server picks up `.env` and verifies `GET /v2/wallet/balances` every 120 seconds.

---

## 3. Opening the Temporary Public Tunnel for Judging
1. Keep the app running in Terminal 1 (`.\.venv\Scripts\python.exe scripts\start.py`).
2. In Terminal 2, start Cloudflare Quick Tunnel:
   ```powershell
   cloudflared tunnel --url http://127.0.0.1:8000
   ```
3. Copy the assigned HTTPS origin **exactly without path or trailing slash** (e.g. `https://example-name.trycloudflare.com`) into `XRAY_PUBLIC_ORIGIN` in `.env`, and restart Terminal 1 (`scripts/start.py`) so origin validation and `Secure` cookies recognize the tunnel origin.
4. Test the HTTPS link from a phone on mobile data in a private browser window (run an edit, trigger a block, confirm separate session state).
5. Note: A Quick Tunnel URL changes if restarted. Keep both terminals open and laptop awake, or inform the organizers if the URL changes.

---

## 4. Point-of-Contact Confirmation & Pending Manual Checks
Ask the Delta Exchange POC early:
> *"Our own read-only India key authenticates the backend. Real Delta prices drive our model. We stop a fully specified paper order on our server before routing and show the audit log. Does this satisfy the order-block requirement, and do you expect any specific testnet proof?"*

**Manual checks pending before submission:**
- [ ] Enter team read-only India key in `.env` and pass `scripts/doctor.py --live`.
- [ ] External device (mobile data, private browser) walkthrough over the HTTPS tunnel URL.
- [ ] Confirm GitHub repository access & clean commit history (remember: exclude `.env`, `data_cache/`, `.venv/`, `node_modules/`, source PDFs, and backup ZIPs).
- [ ] Regenerate `README.pdf` if live key metrics change (`.\.venv\Scripts\python.exe scripts\render_readme.py`), verify 2 A4 pages, and re-run `scripts\backup.py`.

---

## 5. Regenerating the Two-Page README PDF & Source Backup
```powershell
.\.venv\Scripts\python.exe scripts/render_readme.py
.\.venv\Scripts\python.exe scripts/backup.py
```
Backups are saved outside the repository in `D:\Algo-X-Ray-backups\` and automatically verified for `README.md` presence and zero secrets.
