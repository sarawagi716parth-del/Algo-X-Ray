# Algo X-Ray — 7-Minute Live Demo & Q&A Script

## Setup Checklist Before Stepping On Stage
1. Confirm `.env` contains the team's read-only `DELTA_INDIA_API_KEY` and `DELTA_INDIA_API_SECRET` (trading disabled).
2. Run `.\.venv\Scripts\python.exe scripts/doctor.py --live` and verify PASS on public feed, historical cache (121/121 Oct 10 bars), read-only key, clock sync, and testnet probe.
3. Start the single-worker server (`.\.venv\Scripts\python.exe scripts/start.py`) and confirm `http://127.0.0.1:8000` loads cleanly.
4. Keep `cloudflared tunnel --url http://127.0.0.1:8000` running in a second terminal if judges need the live HTTPS link, with `XRAY_PUBLIC_ORIGIN` set in `.env`.
5. Keep a hotspot ready as network fallback and verify the local historical cache (`data_cache/history/`) is intact.

---

## 7-Minute Walkthrough

| Time | Live Action | What to Point Out |
| --- | --- | --- |
| **0:00–0:40** | Open the header and top banner | State Priya's question: *"If I add this strategy and the market crashes, how much could all my strategies lose together? Would I cross my ₹ limit even with stops?"* Point to the live Delta India feed age (seconds), team-key verification badge, and `Reference strategies · Paper entries only`. |
| **0:40–1:35** | Inspect left Build Plan panel | Show ₹2,00,000 capital, ₹30,000 max loss tolerance, existing **BTC Premium (A)** + **ETH Range (B)** at ₹66,000 each, and candidate **Hybrid (C)** at ₹66,000 (20% stops, ₹2,000 idle). Point out the simple sanity check: nominal stop sum is ₹39,600 (> ₹30,000 by ₹9,600), which does not tell us real crash loss. |
| **1:35–2:35** | Click **Why? (Fingerprints & legs)** | Show live Delta India option strikes, expiries, integer lots, and Black-76 repricing (±5% underlying, +10 vol pts). Point out that **Hybrid** is labelled mixed/balanced, yet repricing shows it loses when volatility rises and shares short-convexity exposure with A & B. |
| **2:35–3:45** | Scroll to **Replay this crash** | Replay **10 Oct 2025 (20:00–22:00 UTC / 11 Oct 01:30–03:30 IST)** on the shared timeline. Jump to the combined worst trough (`●`). Contrast **No stop** vs **Ideal stop** vs **Stressed exit** (with 2% drag / delay sensitivity) and show *n of m* losing together. |
| **3:45–4:55** | Scroll to **Compare plans** | Click **Swap at equal amount & find smaller size**. Try the **₹45,000 × 3** preset, compare equal-capital swaps (e.g. Trend or ETH Downside), and invite a judge to edit an allocation or stress assumption live—let the recomputed server result stand honestly. |
| **4:55–6:10** | Scroll to **Pre-entry guard** | Set a budget below an observed nonzero scenario loss (or use the breaching plan). Check the consent box, click **Approve entry guard** (status becomes `PAUSED BREACH`), click **Try paper entry**, and show the **ENTRY BLOCKED SERVER-SIDE** receipt (`Queue count: 0 → 0`, `Exchange orders sent = 0`, audit UUID). Then **Revoke**, test a qualifying plan/budget, re-arm, and show `Queue count: 0 → 1` with `Exchange orders sent = 0`. |
| **6:10–7:00** | Open **Evidence → Delta Value & Overlap** | Quantify reduction in budget excess `max(0, L_before − B) − max(0, L_after − B)`, capital retained, idle cash, and structural overlap (`1 / (w^T O w)` across worst-10 stress days). Explain where Delta Exchange would integrate this beside *Subscribe* and outline the randomized no-money pilot hypothesis. |

---

## Fallback Path (If Venue Internet Drops)
1. The app automatically labels the feed `STALE` / `OFFLINE`, suspends armed entry approvals, and keeps the cached **10 Oct 2025** & **90-day stress** datasets visible for inspection (and custom synthetic scenarios working).
2. Reconnect via mobile hotspot, re-run `.\.venv\Scripts\python.exe scripts/doctor.py --live` (re-check IP allowlist if the key uses one), and click **Retry live snapshot** in the UI.

---

## 3-Minute Q&A Grounded Responses
- **"Why not just add the stops?"** — Open *Compare plans*: nominal stops sum to ₹39,600 regardless of strategy type, whereas shared-clock replay shows gains/losses offsetting at the same timestamp, gap/drag beyond the stop trigger, and how swapping to a diversifying strategy changes combined loss at the same allocated capital.
- **"Are these real Marketplace bots?"** — No; open *Evidence → Legs & Greeks*. They are five transparent **Reference strategies** built on live Delta India instruments because no public Marketplace intraday P&L or private subscriber position feed exists.
- **"Are those actual exchange fills?"** — No; open *Evidence → Formulas & Stops*. Price paths are historical Delta India marks (`MARK:BTCUSD`, `MARK:ETHUSD`), while option repricing, IV shocks, and stop exits/drag are explicitly disclosed mark-to-model simulations.
- **"What is the AI?"** — Live Black-76 repricing across ±5% price and +10 vol-point shocks, analytical Greeks, deterministic exposure classification (independent of card names), and explicit abstention (`Not enough evidence` / `Depends on execution`). Unvalidated ML was intentionally omitted from the gate.
- **"What did you block?"** — Open *Evidence → Order Audit*. We blocked a fully specified candidate paper batch (`symbol`, `product_id`, `side`, `integer_lots`) server-side before local paper queue insertion, with `exchange_orders_sent = 0` and zero exchange write routes in code.
