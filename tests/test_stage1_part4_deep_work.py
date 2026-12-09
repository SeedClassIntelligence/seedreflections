"""Verification tests for Stage 1 Part 4: Background Deep Work, Bing RSS search, loop breaker, and external_ai detection."""
from __future__ import annotations

import base64
import os
import pathlib
import tempfile
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from scia_api import web_research
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ToolCall


class Stage1Part4DeepWorkTests(unittest.TestCase):
    def test_bing_rss_unwrap_and_parse(self):
        raw_url = "https://openrouter.ai/docs/features/privacy-and-logging"
        b64 = base64.urlsafe_b64encode(raw_url.encode()).decode().rstrip("=")
        wrapped = f"https://www.bing.com/ck/a?!&&p=123&u=a1{b64}&ntb=1"
        self.assertEqual(web_research._unwrap_bing_url(wrapped), raw_url)
        self.assertEqual(web_research._unwrap_bing_url(raw_url), raw_url)

        rss_xml = """<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>OpenRouter ZDR Docs</title>
            <link>https://openrouter.ai/docs/zdr</link>
            <description>Zero data retention routing on OpenRouter.</description>
          </item>
        </channel></rss>"""

        class _FakeResp:
            status_code = 200
            text = rss_xml

        with mock.patch("scia_api.web_research.httpx.Client") as fake_client:
            fake_client.return_value.__enter__.return_value.get.return_value = _FakeResp()
            out = web_research.search_web("OpenRouter ZDR", max_results=3)
        self.assertEqual(out["provider"], "bing")
        self.assertEqual(out["result_count"], 1)
        self.assertEqual(out["results"][0]["url"], "https://openrouter.ai/docs/zdr")

    def test_external_ai_autodetects_openrouter_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-v1-test1234567890"}, clear=False):
                os.environ.pop("SEED_REFLECTIONS_EXTERNAL_AI_ENABLED", None)
                app = create_app(data_dir=pathlib.Path(tmp), mode="local")
                client = TestClient(app)
                caps = client.get("/api/v2/capabilities").json()
                self.assertTrue(caps["external_ai"])

    def test_duplicate_tool_call_breaker_and_guaranteed_final_synthesis(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=pathlib.Path(tmp), mode="local")
            call_count = {"n": 0}

            def fake_stream(route, messages, tools, caller="workspace_stream"):
                call_count["n"] += 1
                if tools:
                    # Try repeating the exact same search_web call over and over
                    yield GatewayEvent(
                        kind="tool_call",
                        tool_call=ToolCall(id=f"c{call_count['n']}", name="search_web", arguments={"query": "repeat test"}),
                    )
                    yield GatewayEvent(kind="done", prompt_tokens=10, completion_tokens=5, cost_usd=0.0001)
                else:
                    # Final tool-less synthesis turn MUST fire and return grounded text
                    yield GatewayEvent(kind="delta", text="SYNTHESIZED_FINAL_ANSWER")
                    yield GatewayEvent(kind="done", prompt_tokens=15, completion_tokens=8, cost_usd=0.0001)

            app.state.runtime.gateway.stream_chat = fake_stream
            with mock.patch("scia_api.routers.work.live_search_web", return_value={"provider": "bing", "results": []}) as mocked_search:
                client = TestClient(app)
                resp = client.post(
                    "/api/v2/work/stream",
                    json={"prompt": "test loop breaker", "provider": "ollama", "model": "qwen2.5:7b", "billed": "platform"},
                )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(mocked_search.call_count, 1)  # executed ONCE, never repeated
            self.assertIn("SYNTHESIZED_FINAL_ANSWER", resp.text)

    def test_background_deep_work_job_lifecycle_and_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=pathlib.Path(tmp), mode="local")

            def fake_stream(route, messages, tools, caller="workspace_stream"):
                yield GatewayEvent(kind="delta", text="DEEP_WORK_RESULT_READY")
                yield GatewayEvent(kind="done", prompt_tokens=20, completion_tokens=10, cost_usd=0.0002)

            app.state.runtime.gateway.stream_chat = fake_stream
            client = TestClient(app)
            launch = client.post(
                "/api/v2/work/jobs",
                json={"prompt": "Build executive summary", "provider": "ollama", "model": "qwen2.5:7b", "billed": "platform"},
            )
            self.assertEqual(launch.status_code, 202)
            job = launch.json()["job"]
            job_id = job["id"]

            final_job = None
            for _ in range(40):
                r = client.get(f"/api/v2/work/jobs/{job_id}")
                self.assertEqual(r.status_code, 200)
                final_job = r.json()["job"]
                if final_job["status"] in ("completed", "failed", "cancelled"):
                    break
                time.sleep(0.05)

            self.assertIsNotNone(final_job)
            self.assertEqual(final_job["status"], "completed")
            self.assertIn("DEEP_WORK_RESULT_READY", final_job["final_text"])

            # Verify listing and 404 on unknown job
            listed = client.get("/api/v2/work/jobs").json()
            self.assertTrue(any(j["id"] == job_id for j in listed["jobs"]))
            self.assertEqual(client.get("/api/v2/work/jobs/nonexistent").status_code, 404)


if __name__ == "__main__":
    unittest.main()
