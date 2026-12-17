"""The SeedFlow switch in the shipped workspace composer: choose a mode, keep it across reloads,
and send it with the chat request."""
import json
from pathlib import Path

import pytest

from tests.test_unified_runtime import UnifiedRuntime


def test_seedflow_switch_sets_and_sends_mode():
    api = pytest.importorskip("playwright.sync_api")
    if not (Path(__file__).resolve().parents[1] / "web/dist-embed/agent-workspace.js").is_file():
        pytest.skip("Build web before running the embedded composer test")
    runtime = UnifiedRuntime("local", {"SEED_REFLECTIONS_HOST": "127.0.0.1"}, fastapi=True)
    try:
        with api.sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.set_default_timeout(25000)
            base = f"http://127.0.0.1:{runtime.port}"
            sent = []

            def fake_stream(route):
                sent.append(json.loads(route.request.post_data or "{}"))
                body = ('event: session\ndata: {"session_id": "s1", "title": "t"}\n\n'
                        'event: step\ndata: {"id": "seedflow-layer-1", "label": "SeedFlow Layer 1 examined", "status": "done"}\n\n'
                        'event: delta\ndata: {"text": "filtered answer"}\n\n'
                        'event: done\ndata: {"session_id": "s1", "seedflow": {"depth": "examined"}}\n\n')
                route.fulfill(status=200, headers={"Content-Type": "text/event-stream"}, body=body)

            page.route("**/api/v2/work/stream", fake_stream)
            page.goto(f"{base}/consumer", wait_until="domcontentloaded")
            page.evaluate("switchDashTab('workspace')")
            pill = page.locator('[data-aw-pop-trigger="seedflow"]')
            page.evaluate("localStorage.setItem('seed_ws_seedflow_mode', 'lean')")  # the old auto-saved key must not override the default
            page.reload(wait_until="domcontentloaded")
            page.evaluate("switchDashTab('workspace')")
            pill = page.locator('[data-aw-pop-trigger="seedflow"]')
            api.expect(pill).to_contain_text("SeedFlow · Seed Packet")
            pill.click()
            menu = page.get_by_role("menu", name="SeedFlow filter")
            api.expect(menu.get_by_role("menuitemradio")).to_have_count(7)
            menu.get_by_role("menuitemradio", name="Examined").click()
            api.expect(pill).to_contain_text("SeedFlow · Examined")

            page.reload(wait_until="domcontentloaded")
            page.evaluate("switchDashTab('workspace')")
            api.expect(page.locator('[data-aw-pop-trigger="seedflow"]')).to_contain_text("SeedFlow · Examined")

            page.locator(".aw-textarea").first.fill("Plan a reentry employment business")
            page.locator(".aw-send-btn").first.click()
            api.expect(page.get_by_text("filtered answer").first).to_be_visible()
            assert sent and sent[-1]["seedflow"] == "examined"
            assert sent[-1]["prompt"] == "Plan a reentry employment business"
            browser.close()
    finally:
        runtime.close()
