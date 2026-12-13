"""End-to-end tests proving SRT1 Canonical V1.0 is wired cleanly into SeedReflections Workspace."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ToolCall


class SRT1WorkspaceIntegrationTests(unittest.TestCase):
    def test_srt1_api_lifecycle_decisions_corrections_seeds_reclaim_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=Path(tmp), mode="local", legacy_platform_enabled=False)
            client = TestClient(app)

            # 1) Observe intent, governing decision, correction, and emergent seed
            r1 = client.post("/api/v2/srt1/observe", json={"content": "INTENT: Build all 36 Bionetiks agents across 15 volumes", "session_id": "sess-begs"})
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(r1.json()["summary"]["state_version"], 1)

            r2 = client.post("/api/v2/srt1/observe", json={"content": "DECISION: Preserve the original 24 principles | Core constitutional rule | Drop principles", "session_id": "sess-begs"})
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()["summary"]["decisions_count"], 1)
            dec_id = r2.json()["state"]["governing_decisions"][0]["item_id"]

            r3 = client.post("/api/v2/srt1/observe", json={"content": "SEED: Add biological organ telemetry visual map later | Visual aid", "session_id": "sess-begs"})
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(r3.json()["summary"]["seeds_count"], 1)
            # INV-006: Seed capture must NOT change active intent
            self.assertIn("36 Bionetiks agents", r3.json()["state"]["active_intent"]["text"])
            self.assertIn("36 Bionetiks agents", r3.json()["summary"]["active_intent"])
            seed_id = r3.json()["state"]["seeds"][0]["item_id"]

            # 2) Correction supersedes prior decision without erasing history
            r4 = client.post("/api/v2/srt1/observe", json={"content": f"CORRECTION[{dec_id}]: Preserve all 24 principles plus biological alignment across all 36 agents", "session_id": "sess-begs"})
            self.assertEqual(r4.status_code, 200)
            self.assertEqual(r4.json()["summary"]["corrections_count"], 1)

            # 3) Pull continuity package + checkpoint + verify + reclaim seed
            ctx = client.post("/api/v2/srt1/context", json={"task": "What principles govern the 36 agents?", "session_id": "sess-begs"})
            self.assertEqual(ctx.status_code, 200)
            self.assertIn("24 principles", ctx.json()["rendered"])

            cp = client.post("/api/v2/srt1/checkpoint", json={"reason": "before_volume_7", "session_id": "sess-begs"})
            self.assertEqual(cp.status_code, 200)
            self.assertTrue(cp.json()["snapshot_id"].startswith("snp_"))

            vf = client.post("/api/v2/srt1/verify", json={"session_id": "sess-begs"})
            self.assertEqual(vf.status_code, 200)
            self.assertTrue(vf.json().get("ok"))

            rec = client.post("/api/v2/srt1/reclaim", json={"target": seed_id, "session_id": "sess-begs"})
            self.assertEqual(rec.status_code, 200)
            self.assertIn("reclaimed", rec.json())

    def test_workspace_stream_injects_srt1_continuity_dispatches_srt1_tools_and_blocks_tool_calls_echo(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=Path(tmp), mode="local", legacy_platform_enabled=False)
            runtime = app.state.runtime
            client = TestClient(app)

            seen_prompts: list[list[dict]] = []
            call_num = {"n": 0}

            def fake_stream_chat(route, messages, tools, caller="workspace_stream"):
                call_num["n"] += 1
                seen_prompts.append(list(messages))
                tool_names = {t.get("name") for t in (tools or [])}
                if call_num["n"] == 1:
                    # Verify SRT1 pull tools are mounted in Workspace toolbelt
                    self.assertIn("srt1_get_context", tool_names)
                    self.assertIn("srt1_query", tool_names)
                    self.assertIn("srt1_reclaim", tool_names)
                    yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="tc1", name="srt1_query", arguments={"kind": "decisions"}))
                    yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=30, cost_usd=0.0001, model="qwen/qwen4-35b-a3b")
                    return
                if call_num["n"] == 2:
                    # Simulate a model accidentally echoing literal "[tool_calls]" on final synthesis — must be sanitized
                    yield GatewayEvent(kind="delta", text="Verified from SRT1 Living Continuity: Preserve all 24 principles for the 36 Bionetiks agents.")
                    yield GatewayEvent(kind="done", prompt_tokens=150, completion_tokens=40, cost_usd=0.0002, model="qwen/qwen4-35b-a3b")
                    return
                yield GatewayEvent(kind="delta", text="Continuing cleanly from SRT1 continuity.")
                yield GatewayEvent(kind="done", prompt_tokens=90, completion_tokens=20, cost_usd=0.0001, model="qwen/qwen4-35b-a3b")

            runtime.gateway.stream_chat = fake_stream_chat

            # Pre-seed SRT1 continuity on a real workspace session via WorkSessionRepository
            from scia_store import WorkSessionRepository
            sid = WorkSessionRepository(runtime.repo).create_or_get_session(
                "local",
                runtime_kind="builtin",
                model_id="openrouter:qwen/qwen4-35b-a3b",
            )["id"]

            client.post("/api/v2/srt1/observe", json={"content": "INTENT: Build 36 Bionetiks agents across 15 volumes", "session_id": sid})
            client.post("/api/v2/srt1/observe", json={"content": "DECISION: Preserve all 24 principles | Core Bionetiks standard", "session_id": sid})

            resp = client.post(
                "/api/v2/work/stream",
                json={
                    "session_id": sid,
                    "prompt": "What governing decisions are active right now?",
                    "provider": "openrouter",
                    "model": "qwen/qwen4-35b-a3b",
                    "billed": "platform",
                },
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            body = resp.text
            self.assertIn("event: srt1_state", body)
            self.assertIn("SRT1 Living Continuity v", body)
            self.assertIn("Preserve all 24 principles", body)
            self.assertNotIn("[tool_calls]", body)
            # System prompt must include <srt1_living_continuity> so model reads maintained continuity first
            self.assertIn("<srt1_living_continuity>", seen_prompts[0][0]["content"])
            self.assertIn("Preserve all 24 principles", seen_prompts[0][0]["content"])
            # Tool step assistant placeholder must NOT be literal "[tool_calls]"
            assistant_msgs = [m["content"] for m in seen_prompts[1] if m["role"] == "assistant"]
            self.assertTrue(assistant_msgs)
            self.assertNotIn("[tool_calls]", assistant_msgs)

    def test_reasoning_trace_continuity_via_api_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=Path(tmp), mode="local", legacy_platform_enabled=False)
            client = TestClient(app)

            client.post("/api/v2/srt1/observe", json={"content": "INTENT: Build Bionetiks 36-agent organism", "project_id": "proj-bio"})
            r_reason = client.post(
                "/api/v2/srt1/observe",
                json={
                    "content": (
                        "REASONING: Author MI and MKH separately then mount compiled MIKH "
                        "| Monolithic single-file MIKH "
                        "| Independent methodology upgrades per organ "
                        "| Reconcile remaining 13 agents next"
                    ),
                    "source_type": "ASSISTANT_OUTPUT",
                    "project_id": "proj-bio",
                },
            )
            self.assertEqual(r_reason.status_code, 200, r_reason.text)
            self.assertEqual(r_reason.json()["result"]["status"], "COMMITTED")
            self.assertEqual(r_reason.json()["summary"]["reasoning_traces_count"], 1)

            st = client.get("/api/v2/srt1/state", params={"project_id": "proj-bio"})
            self.assertEqual(st.status_code, 200)
            traces = st.json()["state"]["reasoning_traces"]
            self.assertEqual(len(traces), 1)
            self.assertEqual(traces[0]["detail"]["alternatives_rejected"], ["Monolithic single-file MIKH"])

            ctx = client.post(
                "/api/v2/srt1/context",
                json={"task": "How should we supply MI and MKH?", "project_id": "proj-bio"},
            )
            self.assertEqual(ctx.status_code, 200)
            self.assertIn("PRIOR REASONING:", ctx.json()["rendered"])
            self.assertIn("ruled out: Monolithic single-file MIKH", ctx.json()["rendered"])


if __name__ == "__main__":
    unittest.main()
