"""Exercise the shipped embed and Library against a disposable local server."""
import json
from pathlib import Path

import pytest

from scripts.archive_baseline import fixture
from tests.test_unified_runtime import UnifiedRuntime


def test_selection_and_original_path(tmp_path):
    api = pytest.importorskip("playwright.sync_api")
    if not (Path(__file__).resolve().parents[1] / "web/dist-embed/agent-workspace.js").is_file():
        pytest.skip("Build web before running the embedded composer test")
    runtime = UnifiedRuntime("local", {"SEED_REFLECTIONS_HOST":"127.0.0.1"}, fastapi=True)
    try:
        with api.sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_default_timeout(25000)
            page.goto(f"http://127.0.0.1:{runtime.port}/consumer", wait_until="domcontentloaded")
            path = tmp_path / "history.zip"
            fixture(path)
            field = page.locator('#workspace-agent-root input[type=file][multiple]').first
            field.set_input_files(str(path))
            api.expect(page.locator(".aw-import-receipts")).to_contain_text("Partial", timeout=25000)
            response = page.request.get(f"http://127.0.0.1:{runtime.port}/api/v2/conversations").json()
            thread = next(c for c in response["conversations"] if c.get("source_id") == "fork" or "amberquartz" in str(c))
            page.evaluate("id => openIdeaSource(id)", thread["id"])
            panel = page.locator("#archive-map-detail")
            panel.locator("#archive-branch-choice").wait_for(state="attached")
            assert "Approved draft" in panel.inner_text() and "Discarded draft" not in panel.inner_text()
            panel.locator("select#archive-branch-choice").select_option("old")
            panel.get_by_text("Discarded draft", exact=True).wait_for()
            assert "Approved draft" not in panel.inner_text()
            page.evaluate("""async () => { await loadArchiveThreads('"Discarded draft"'); }""")
            assert page.evaluate("archiveConversationTotal") == 1
            page.evaluate("id => openArchiveConversation(id)", thread["id"])
            page.wait_for_function("activeWorkingThreadDetail.branch.selected === 'old' && !document.querySelector('#archive-map-detail').innerText.includes('Opening')")
            assert "Discarded draft" in panel.inner_text()
            page.evaluate("switchDashTab('workspace')")
            batch = [{"name": f"conversations-{i:03}.json", "mimeType": "application/json",
                      "buffer": json.dumps([{"id": f"item-{i}", "title": f"Item {i}",
                                            "messages": [{"role": "user", "content": f"test {i}"}]}]).encode()}
                     for i in range(14)]
            batch[6]["buffer"] = b""
            field.set_input_files(batch)
            api.expect(page.locator(".aw-import-receipts summary")).to_contain_text("13 processed", timeout=90000)
            items = page.locator(".aw-import-receipts li")
            assert items.count() == 14
            assert "Failed" in items.nth(6).text_content()
            assert "Processed" in items.last.text_content()
            browser.close()
    finally:
        runtime.close()


def test_reload_and_reselect_resumes_without_resending_first_part(tmp_path):
    api = pytest.importorskip("playwright.sync_api")
    runtime = UnifiedRuntime("local", {"SEED_REFLECTIONS_HOST":"127.0.0.1"}, fastapi=True)
    try:
        with api.sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_default_timeout(60000)
            page.goto(f"http://127.0.0.1:{runtime.port}/consumer", wait_until="domcontentloaded")
            path = tmp_path / "resume.zip"
            fixture(path)
            import zipfile
            with zipfile.ZipFile(path,"a") as z:
                z.writestr("padding.txt",b"x" * (4*1024**2))
            field = page.locator('#workspace-agent-root input[type=file][multiple]').first
            sent = []
            def intercept(route):
                sent.append(route.request.url.split("offset=")[1].split("&")[0])
                if len(sent)==2:
                    route.abort()
                else:
                    route.continue_()
            page.route("**/imports/parts/*",intercept)
            with page.expect_event("requestfailed",predicate=lambda r: "offset=4194304" in r.url):
                field.set_input_files(str(path))
            page.reload(wait_until="domcontentloaded")
            field.set_input_files(str(path))
            api.expect(page.locator(".aw-import-receipts")).to_contain_text("Partial",timeout=60000)
            assert sent == ["0","4194304","4194304"]
            browser.close()
    finally:
        runtime.close()
