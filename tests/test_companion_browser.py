"""The selected-source companion stays in the existing Workspace."""
import json
import unittest
from tests.test_unified_runtime import UnifiedRuntime

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Playwright is not installed")
class CompanionBrowserTests(unittest.TestCase):
    def test_pair_approve_and_review_draft_in_workroom(self):
        runtime = UnifiedRuntime("local", {"SEED_REFLECTIONS_COMPANION_ENABLED": "1"})
        try:
            runtime.request("POST", "/api/v2/imports", {"filename":"source.json", "data":[{
                "id":"source-a", "title":"Hosting and backups", "messages":[{
                    "id":"m1", "role":"user", "content":"We decided to rehearse a restore before launch."}]}]})
            source = runtime.request("GET", "/api/v2/conversations")[1]["conversations"][0]
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{runtime.port}/consumer-dashboard.html", wait_until="domcontentloaded")
                page.get_by_role("button", name="Local agent").wait_for()
                page.wait_for_function("() => uploadedConversations.length > 0", timeout=10000)
                page.get_by_role("button", name="Local agent").click()
                page.get_by_role("button", name="Get pairing code").click()
                code = page.locator(".companion-code").inner_text()
                claim = runtime.request("POST", "/api/v2/companion/pair/claim", {
                    "code":code, "name":"Browser fixture computer"})[1]
                page.wait_for_function("() => companionDeviceId !== null", timeout=10000)
                page.select_option("#companion-source", source["id"])
                page.fill("#companion-prompt", "Draft a restore plan")
                page.get_by_role("button", name="Start local agent").click()
                page.wait_for_function("() => companionJobId !== null && document.querySelector('#companion-job')?.textContent.includes('queued')")
                job_id = page.evaluate("companionJobId")
                claim_status, claimed = runtime.request("POST", f"/api/v2/companion/device/jobs/{job_id}/claim", {},
                                                        token=claim["token"])
                self.assertEqual(claim_status, 200, claimed)
                grant = claimed["source_grant_token"]
                card = {"requestId":"browser-request-00001", "requestType":"permission",
                        "title":"Read selected source", "subtitle":json.dumps({"conversation_id":source["id"]}),
                        "tool_name":"seedreflections_read_conversation"}
                status, _ = runtime.request("POST", f"/api/v2/companion/device/jobs/{job_id}/permission",
                                            {"card":card}, token=claim["token"])
                self.assertEqual(status, 200)
                page.get_by_role("button", name="Allow once").wait_for(timeout=10000)
                page.get_by_role("button", name="Allow once").click()
                page.wait_for_function("() => document.querySelector('#companion-job')?.textContent.includes('running')")
                read = {"jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{
                    "name":"read_conversation", "arguments":{"conversation_id":source["id"]}}}
                self.assertEqual(runtime.request("POST", "/mcp", read, token=grant)[0], 200)
                answer = "Draft a restore plan.\nQuote: We decided to rehearse a restore before launch.\nSource: Hosting and backups, message 0."
                status, _ = runtime.request("POST", f"/api/v2/companion/device/jobs/{job_id}/complete", {
                    "source_message":0, "source_quote":"We decided to rehearse a restore before launch.",
                    "source_title":"Hosting and backups", "output":answer}, token=claim["token"])
                self.assertEqual(status, 200)
                page.get_by_text("Quote matched:").wait_for(timeout=10000)
                page.get_by_role("button", name="Save as draft").click()
                page.get_by_text("Saved to Work artifacts.").wait_for(timeout=10000)
                page.set_viewport_size({"width":390, "height":844})
                page.wait_for_timeout(400)
                layout = page.evaluate("""() => ({width: document.documentElement.scrollWidth,
                    viewport: innerWidth, panel: document.querySelector('#companion-work').getBoundingClientRect().width})""")
                self.assertLessEqual(layout["width"], layout["viewport"] + 2, layout)
                self.assertGreater(layout["panel"], 200, layout)
                self.assertFalse(errors, errors)
                browser.close()
        finally:
            runtime.close()
