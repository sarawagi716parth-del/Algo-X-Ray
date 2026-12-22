"""Playwright end-to-end browser verification on desktop (1366x768) and mobile (390x844, 360x800)."""

from __future__ import annotations

import os
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

from backend.app import create_app
from backend.delta.feed import MarketFeedCollector
from backend.delta.history import HistoryCacheStore
from backend.settings import PROJECT_ROOT, load_settings
from tests.conftest import (
    make_fixture_crash_series,
    make_fixture_hourly_bars,
    make_fixture_snapshot,
    make_fixture_stress_days,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_server(tmp_path: Path, use_live_feed: bool = False):
    port = _free_port()
    settings = load_settings(
        env_path=(PROJECT_ROOT / ".env") if use_live_feed else (tmp_path / "no.env"),
        environ={"XRAY_PORT": str(port)},
        cache_dir=PROJECT_ROOT / "data_cache" if use_live_feed else tmp_path,
    )
    if use_live_feed:
        app = create_app(settings=settings, start_background=True)
    else:
        # Use the local report when installed. Missing model remains a supported state.
        models = PROJECT_ROOT / "data_cache" / "models"
        if (models / "exposure_gbdt.joblib").is_file():
            (tmp_path / "models").mkdir(exist_ok=True)
            for name in ("exposure_gbdt.joblib", "exposure_gbdt_report.json"):
                if (models / name).is_file():
                    shutil.copyfile(models / name, tmp_path / "models" / name)
        collector = MarketFeedCollector(settings)
        collector.latest_snapshot = make_fixture_snapshot()
        hist_store = HistoryCacheStore(tmp_path)
        hist_store.save_series(make_fixture_crash_series())
        hist_store.save_hourly_context(*make_fixture_hourly_bars(), make_fixture_stress_days(), "MARK:BTCUSD", "MARK:ETHUSD")
        app = create_app(settings=settings, collector=collector, history_store=hist_store, start_background=False)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait until listening (longer budget for live feed/auth startup)
    ready = False
    for _ in range(240):
        if not thread.is_alive():
            raise RuntimeError("Uvicorn test server thread exited before binding port.")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                ready = True
                break
        except OSError:
            time.sleep(0.15)
    if not ready:
        raise RuntimeError(f"Uvicorn test server did not bind 127.0.0.1:{port} within 36s.")
    return server, thread, f"http://127.0.0.1:{port}"


@pytest.mark.browser
def test_browser_full_user_journey_desktop_and_mobile(tmp_path: Path):
    use_live = os.environ.get("XRAY_BROWSER_LIVE", "0") == "1"
    shot_dir = Path(os.environ.get("XRAY_SCREENSHOT_DIR", str(tmp_path)))
    shot_dir.mkdir(parents=True, exist_ok=True)

    server, thread, base_url = _start_server(tmp_path, use_live_feed=use_live)
    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()

            # 1. Desktop 1366x768 check
            ctx = browser.new_context(viewport={"width": 1366, "height": 768})
            page = ctx.new_page()
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(base_url, wait_until="domcontentloaded")
            page.get_by_text("Scenario loss with stressed exits").wait_for(timeout=20000)

            # Check first-screen horizontal overflow = 0 and chart non-clipped
            overflow_desktop = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
            assert overflow_desktop is False
            page.screenshot(path=str(shot_dir / "after-1366.png"))
            page.get_by_role("button", name="Replay crash").click()
            slider = page.locator("#workspace input[type=range]")
            slider.press("Home")
            slider.press("ArrowRight")
            assert slider.input_value() == "1"
            svg_box = page.locator("svg.chart-svg").bounding_box()
            assert svg_box is not None and svg_box["width"] > 400 and svg_box["height"] > 150

            # Save initial desktop screenshot (1366x768)
            page.get_by_role("button", name="Back to result").click()
            page.get_by_role("button", name="Inspect legs").click()
            page.get_by_role("tab", name="Legs & Greeks", selected=True).wait_for()
            page.keyboard.press("Escape")
            page.get_by_role("button", name="Replay crash").click()
            assert slider.input_value() == "1"
            page.get_by_role("button", name="Back to result").click()

            # Edit allocation to non-preset value (₹55,000) and stop % to 25%
            cand_alloc = page.locator("#cand-alloc")
            cand_alloc.fill("55000")
            page.locator("#cand-stop").fill("25")
            page.wait_for_timeout(700)
            page.get_by_text("Portfolio risk preview").wait_for()

            # Expand collapsible advanced simulation settings and switch to custom shock
            page.locator("#editor summary").filter(has_text="Advanced").click()
            page.locator("#scenario-kind").select_option("custom")
            page.wait_for_timeout(700)
            page.locator("#custom-btc").fill("-20")
            page.locator("#custom-eth").fill("-25")
            page.wait_for_timeout(800)

            # Set tight budget ₹5,000 to verify breach -> approve -> blocked attempt
            page.locator("#budget-input").fill("5000")
            page.wait_for_timeout(800)
            page.get_by_text("over your ₹5,000 budget").wait_for(timeout=10000)

            # Approve guard on breaching plan
            page.get_by_role("button", name="Review guard").click()
            consent_box = page.locator("section[aria-labelledby='guard-heading'] input[type='checkbox']").first
            consent_box.check()
            page.get_by_role("button", name="Approve entry guard").click()
            page.get_by_text("Paused · Over budget").wait_for(timeout=5000)

            # Try paper entry -> must be BLOCKED, queue stays 0
            page.get_by_role("button", name="Try paper entry").click()
            page.get_by_text("ENTRY BLOCKED SERVER-SIDE").wait_for(timeout=5000)
            page.get_by_text("Paper queue count: 0 → 0").wait_for()

            # Revoke, set generous budget ₹1,80,000, re-approve, and attempt -> QUEUED_LOCAL_PAPER (0 -> 1)
            page.get_by_role("button", name="Revoke").click()
            page.locator("#budget-input").fill("180000")
            page.wait_for_timeout(800)
            page.get_by_text("Within budget", exact=True).wait_for(timeout=10000)
            page.get_by_role("button", name="Approve entry guard").click()
            page.get_by_text("Guard: Watching prices").wait_for(timeout=5000)
            page.get_by_role("button", name="Try paper entry").click()
            page.get_by_text("ACCEPTED INTO LOCAL PAPER QUEUE").wait_for(timeout=5000)
            page.get_by_text("Paper queue count: 0 → 1").wait_for()

            # Compare plans
            with page.expect_response("**/api/compare") as compared:
                page.get_by_role("button", name="Compare alternatives").click()
            result = compared.value.json()
            assert result["snapshot_id"] and result["analysis_id"]
            page.get_by_text("Compare and resize in ₹1,000 steps").wait_for(timeout=10000)

            # Open Evidence -> AI & ML Validation tab and verify heatmap & metrics
            page.get_by_role("button", name="AI & ML").click()
            page.get_by_role("dialog").wait_for(timeout=5000)
            page.get_by_text("Observational exposure classifier only:").wait_for(timeout=5000)
            if all((PROJECT_ROOT / "data_cache/models" / name).exists() for name in ("exposure_gbdt_report.json", "exposure_gbdt.joblib")):
                page.get_by_text("Confusion Matrix").wait_for(timeout=5000)
            else:
                page.get_by_text("ML validation report unavailable").wait_for()
            page.screenshot(path=str(shot_dir / "after_ml_tab.png"), full_page=False)

            # Switch to Monte Carlo & ES99 tab, run interactive POST /api/es99 simulation, verify histogram
            page.get_by_role("tab", name="Monte Carlo & ES99").click()
            page.locator("#es99-jump-pct").fill("-20")
            page.locator("#es99-jump-prob").fill("25")
            page.get_by_role("button", name="Run Simulation").click()
            page.get_by_text("Simulated 2-Hour Portfolio Loss Distribution").wait_for(timeout=8000)
            page.screenshot(path=str(shot_dir / "after_es99_tab.png"), full_page=False)

            page.keyboard.press("Escape")
            page.get_by_role("dialog").wait_for(state="detached")

            # Reset demo
            page.get_by_role("button", name="Reset").click()
            page.wait_for_timeout(700)
            assert page.locator("#budget-input").input_value() == "30000"

            ctx.close()

            # 2. Desktop 1920x1080 + Mobile 390x844 and 360x800 checks (no horizontal overflow)
            for width, height, tag in [(1920, 1080, "after_1920"), (390, 844, "after_mobile_390"), (360, 800, "after_mobile_360")]:
                m_ctx = browser.new_context(viewport={"width": width, "height": height})
                m_page = m_ctx.new_page()
                m_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
                m_page.on("pageerror", lambda e: page_errors.append(str(e)))
                m_page.goto(base_url, wait_until="domcontentloaded")
                m_page.get_by_text("Scenario loss with stressed exits").wait_for(timeout=20000)
                m_overflow = m_page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
                assert m_overflow is False, f"Horizontal overflow detected at {width}x{height}"
                m_page.screenshot(path=str(shot_dir / f"{tag}.png"), full_page=True)
                m_page.screenshot(path=str(shot_dir / f"after-{width}.png"))
                for action, heading in [("Replay crash","replay"), ("Review guard","guard"), ("Compare alternatives","compare")]:
                    m_page.get_by_role("button", name=action).click()
                    m_page.locator(f"#{heading}-heading").wait_for()
                    if heading == "compare":
                        m_page.get_by_text("Compare and resize in").wait_for(timeout=5000)
                    assert m_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    if width in (390, 1920):
                        m_page.screenshot(path=str(shot_dir / f"{heading}-{width}.png"))
                m_ctx.close()

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Page errors: {page_errors}"


@pytest.mark.browser
def test_es99_tracks_only_current_analysis_and_settings(tmp_path: Path):
    """Exercise real paired blocks, including the demo budget round trip."""
    server, thread, url = _start_server(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            with page.expect_response("**/api/analyze") as initial:
                page.goto(url)
            analysis = initial.value.json()
            jump = page.locator("#es99-jump-pct")
            run = page.get_by_role("button", name="Run Simulation")
            meta = page.locator(".run-meta")
            loss = page.get_by_text("ES99 (Worst 1% Average)").locator("..").locator(".metric-val")

            def open_drawer():
                page.get_by_role("button", name="Evidence", exact=True).click()
                page.get_by_role("tab", name="Monte Carlo").click()
                jump.wait_for()

            def simulate():
                with page.expect_response("**/api/es99") as response:
                    run.click()
                assert response.value.request.post_data_json["analysis_id"] == analysis["analysis_id"]
                data = response.value.json()
                meta.wait_for()
                assert analysis["analysis_id"] in meta.text_content()
                assert analysis["snapshot_id"] in meta.text_content()
                assert str(data["seed"]) in meta.inner_text()
                assert float(jump.input_value()) == data["jump_pct"]
                assert int(loss.inner_text().replace("₹", "").replace(",", "")) == (data["es99_loss_paise"] + 50) // 100
                return data["es99_loss_paise"]

            open_drawer()
            jump.fill("-15")
            assert page.locator("#es99-jump-prob").input_value() == "5"
            assert page.locator("#es99-paths").input_value() == "2000"
            first = simulate()
            page.keyboard.press("Escape")
            open_drawer()
            assert loss.is_visible()
            page.keyboard.press("Escape")
            for budget in ("20000", "50000", "30000"):
                with page.expect_response("**/api/analyze") as updated:
                    page.locator("#budget-input").fill(budget)
                analysis = updated.value.json()
                assert analysis["request"]["budget_inr"] == int(budget)
                page.get_by_role("button", name="Compare alternatives").wait_for()
                page.locator("#decision [role=status]").wait_for(state="hidden")
            open_drawer()
            assert jump.input_value() == "-15"
            assert not loss.count()
            page.get_by_text("Run simulation to see ES99").wait_for()
            assert simulate() == first
            jump.fill("-10")
            assert not loss.count()
            default = simulate()
            assert default != first and default == analysis["es99"]["es99_loss_paise"]

            # Hold a response in the browser while a newer run finishes.
            held = []
            page.route("**/api/es99", lambda route: held.append(route), times=1)
            run.click()
            page.get_by_text("Running…", exact=True).wait_for()
            jump.fill("-18")
            jump.fill("-15")
            page.locator("#es99-jump-prob").fill("7")
            page.locator("#es99-paths").fill("2500")
            simulate()
            held[0].fulfill(json=analysis["es99"])
            page.wait_for_timeout(100)
            assert "-15% jump · 7% probability · 2500 paths" in meta.inner_text()
            assert page.locator(".drawer-panel").evaluate("el => el.scrollWidth <= el.clientWidth")
            page.route("**/api/es99", lambda route: route.fulfill(status=503), times=1)
            run.click()
            page.get_by_text("Simulation failed", exact=False).wait_for()
            assert not loss.count()
            simulate()
            page.keyboard.press("Escape")
            with page.expect_response("**/api/analyze"):
                page.get_by_role("button", name="Refresh", exact=True).click()
            open_drawer()
            assert jump.input_value() == "-15" and not loss.count()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
