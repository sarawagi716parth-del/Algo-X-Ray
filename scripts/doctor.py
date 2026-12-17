"""Diagnostics CLI for Algo X-Ray (--public and --live checks, redacted output)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.delta.auth import verify_read_only_key
from backend.delta.client import DeltaReadOnlyClient
from backend.delta.feed import MarketFeedCollector, probe_testnet
from backend.delta.history import OCT_10_2025_EVENT_ID, HistoryCacheStore
from backend.delta.models import AuthState
from backend.settings import load_settings


def fmt_ist(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    ist = dt.astimezone(timezone(timedelta(hours=5, minutes=30)))
    return ist.strftime("%Y-%m-%d %H:%M:%S IST")


async def run_doctor(live_mode: bool) -> int:
    settings = load_settings()
    client = DeltaReadOnlyClient()
    collector = MarketFeedCollector(settings, client)
    history_store = HistoryCacheStore(settings.cache_dir)

    rows: list[tuple[str, str, str, str]] = []
    required_failures: list[str] = []

    # 1. Environment & Dependencies
    dist_ok = (ROOT / "frontend" / "dist" / "index.html").is_file()
    rows.append((
        "Frontend dist",
        "PASS" if dist_ok else "WARN",
        "frontend/dist/index.html present" if dist_ok else "Not built yet",
        "" if dist_ok else "Run npm --prefix frontend run build or python scripts/bootstrap.py",
    ))

    # 2. Public Delta India feed
    try:
        snap = await collector.refresh_once()
        btc_q = snap.perpetuals.get("BTCUSD")
        eth_q = snap.perpetuals.get("ETHUSD")
        btc_opts = [o for o in snap.options.values() if o.underlying == "BTC"]
        eth_opts = [o for o in snap.options.values() if o.underlying == "ETH"]
        feed_ok = btc_q is not None and eth_q is not None and not snap.is_stale
        detail = (
            f"BTCUSD={btc_q.mark_price:.2f} ETHUSD={eth_q.mark_price:.2f} | "
            f"opts BTC={len(btc_opts)} ETH={len(eth_opts)} | "
            f"as_of={fmt_ist(snap.as_of_utc)} | age={snap.max_quote_age_seconds:.1f}s"
            if btc_q and eth_q
            else "Missing primary perpetual marks"
        )
        rows.append((
            "Public India feed",
            "PASS" if feed_ok else "FAIL",
            detail,
            "" if feed_ok else f"Check network or clock: {', '.join(snap.stale_reasons)}",
        ))
        if not feed_ok:
            required_failures.append("Public India feed stale or incomplete")
    except Exception as exc:
        rows.append((
            "Public India feed",
            "FAIL",
            settings.redact_text(str(exc)),
            "Verify internet access to https://api.india.delta.exchange",
        ))
        required_failures.append("Public India feed unreachable")

    # 3. Historical cache & fallback check
    oct_series = history_store.load_series(OCT_10_2025_EVENT_ID)
    all_series = history_store.list_series()
    _, _, stress_days, _ = history_store.load_hourly_context()
    if oct_series and oct_series.actual_bars >= 100:
        hist_status = "PASS"
        hist_detail = (
            f"Oct10={oct_series.actual_bars}/{oct_series.expected_bars} bars ({oct_series.price_type}); "
            f"events={len(all_series)}; stress_days={len(stress_days)}"
        )
        hist_action = ""
    elif all_series:
        hist_status = "WARN"
        hist_detail = f"Oct10 missing; fallback={all_series[0].event_id} ({all_series[0].actual_bars} bars)"
        hist_action = "Run .\\.venv\\Scripts\\python.exe scripts/warm_history.py"
        if live_mode:
            required_failures.append("Primary Oct 10 historical cache missing")
    else:
        hist_status = "FAIL" if live_mode else "WARN"
        hist_detail = "No cached historical events"
        hist_action = "Run .\\.venv\\Scripts\\python.exe scripts/warm_history.py"
        if live_mode:
            required_failures.append("Historical data not warmed")
    rows.append(("Historical cache", hist_status, hist_detail, hist_action))

    # 4. Team India key authentication
    auth_res = await verify_read_only_key(client, settings, environment="india_production")
    if auth_res.state == AuthState.VERIFIED:
        auth_status = "PASS"
        auth_action = ""
    elif auth_res.state == AuthState.PENDING_KEY and not live_mode:
        auth_status = "PENDING"
        auth_action = "Copy .env.example to .env and add read-only DELTA_INDIA_API_KEY/SECRET when ready"
    else:
        auth_status = "FAIL"
        auth_action = "Verify read-only India key/secret in .env, IP allowlist, and UTC clock"
        if live_mode:
            required_failures.append(f"Team key check failed ({auth_res.state.value})")
    rows.append((
        "India read-only key",
        auth_status,
        settings.redact_text(auth_res.message),
        auth_action,
    ))

    # 5. Clock check
    if auth_res.clock_skew_seconds is not None:
        skew = abs(auth_res.clock_skew_seconds)
        clk_ok = skew <= 3.0
        rows.append((
            "UTC clock check",
            "PASS" if clk_ok else "FAIL",
            f"skew={auth_res.clock_skew_seconds:+.2f}s vs Delta server Date",
            "" if clk_ok else "Sync Windows time (w32tm /resync); Delta signature window is 5s",
        ))
        if not clk_ok and live_mode:
            required_failures.append("Clock skew exceeds 3s")
    else:
        rows.append((
            "UTC clock check",
            "INFO",
            f"local={datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
            "Run --live with India key for server Date header comparison",
        ))

    # 6. Isolated Testnet probe
    tn = await probe_testnet(client, settings)
    tn_detail = (
        f"BTCUSD={tn.observed_mark_price:.2f} at {fmt_ist(tn.checked_at_utc)}"
        if tn.public_ok and tn.observed_mark_price
        else (tn.error or "Unavailable")
    )
    if tn.auth_status is not None:
        tn_detail += f" | auth={tn.auth_status.state.value}"
    rows.append((
        "Testnet probe",
        "PASS" if tn.public_ok else "WARN",
        tn_detail,
        "" if tn.public_ok else "Check connectivity to https://cdn-ind.testnet.deltaex.org",
    ))

    print("\nAlgo X-Ray Doctor Report")
    print("=" * 96)
    print(f"{'Check':<22} | {'Status':<8} | {'Details'}")
    print("-" * 96)
    for name, status, detail, action in rows:
        print(f"{name:<22} | {status:<8} | {detail}")
        if action:
            print(f"{'':<22} | {'Action':<8} | {action}")
    print("=" * 96)

    if live_mode and required_failures:
        print("LIVE CHECK FAILED:")
        for f in required_failures:
            print(f" - {f}")
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Algo X-Ray diagnostics")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--public", action="store_true", help="Verify public feeds and local setup without keys")
    group.add_argument("--live", action="store_true", help="Require live India auth, fresh quotes, and history")
    args = parser.parse_args()
    return asyncio.run(run_doctor(live_mode=args.live))


if __name__ == "__main__":
    raise SystemExit(main())
