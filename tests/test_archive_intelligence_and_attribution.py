"""Tests for archive-wide SQL inventory, smart title cleanup, Library A-Z sorting,
reasoning routing, narration suppression, descriptive tool labels, and permanent AI model attribution."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest

from fastapi.testclient import TestClient

from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ToolCall
from scia_api.model_router import classify_task_lane
from scia_store.title_clean import clean_conversation_title, is_noisy_title


class ArchiveIntelligenceAndAttributionTests(unittest.TestCase):
    def test_title_cleaning_strips_boilerplate_and_preserves_good_titles(self):
        self.assertTrue(is_noisy_title("AGENTS.md instructions for C:\\Users\\SEEDN\\..."))
        self.assertTrue(is_noisy_title("pick up where we left off..."))
        self.assertFalse(is_noisy_title("SCIA MIKH Factory 79-Section Architecture"))

        cleaned = clean_conversation_title(
            "AGENTS.md instructions for C:\\Users\\SEEDN\\Downloads\\SCIA",
            messages=[
                {"role": "user", "content": "# AGENTS.md instructions for C:\\Users\\SEEDN\n\nLet's design the SCIA MIKH Factory deployment roadmap for Q4."},
                {"role": "assistant", "content": "Sure, let's break down the SCIA MIKH Factory roadmap."},
            ],
            platform="codex",
        )
        self.assertNotIn("AGENTS.md", cleaned)
        self.assertIn("SCIA", cleaned)

        kept = clean_conversation_title(
            "SeedReflections Pricing & Launch Plan",
            messages=[{"role": "user", "content": "Hello"}],
            platform="chatgpt",
        )
        self.assertEqual(kept, "SeedReflections Pricing & Launch Plan")

    def test_archive_wide_questions_route_to_reasoning(self):
        lane, reason = classify_task_lane("what project is discuseed the most in my archieve")
        self.assertEqual(lane, "reasoning")
        self.assertTrue(reason)

        lane2, _ = classify_task_lane("Tally every conversation across my archive and rank my top projects")
        self.assertEqual(lane2, "reasoning")

    def test_library_sorting_and_retroactive_title_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=pathlib.Path(tmp), mode="local")
            client = TestClient(app)
            ws_id = client.get("/api/v2/session").json()["session"]["workspace_id"]
            # Seed conversations directly with noisy & unordered titles
            convs = [
                {
                    "title": "Zebra Project Planning",
                    "platform": "chatgpt",
                    "created_at": "2026-10-01T10:00:00Z",
                    "messages": [{"role": "user", "content": "Planning Zebra milestones"}],
                },
                {
                    "title": "Alpha SCIA Launch",
                    "platform": "claude",
                    "created_at": "2026-10-05T10:00:00Z",
                    "messages": [{"role": "user", "content": "SCIA architecture review"}],
                },
                {
                    "title": "AGENTS.md instructions for C:\\Users\\SEEDN\\project",
                    "platform": "codex",
                    "created_at": "2026-10-03T10:00:00Z",
                    "messages": [{"role": "user", "content": "Build LegalTrigger filing workflow for attorneys"}],
                },
            ]
            app.state.runtime.repo.import_conversations(ws_id, convs)

            # Manually insert one uncleaned noisy title directly to verify retroactive cleanup endpoint
            with app.state.runtime.repo.db.connect() as conn:
                conn.execute(
                    "UPDATE conversations SET title = ? WHERE platform = 'codex'",
                    ("pick up where we left off...",),
                )

            # Clean titles endpoint should repair the noisy title
            res_clean = client.post("/api/v2/conversations/clean-titles")
            self.assertEqual(res_clean.status_code, 200)
            payload = res_clean.json()
            self.assertGreaterEqual(payload["cleaned"], 1)

            # Verify A -> Z sorting
            res_az = client.get("/api/v2/conversations?sort=title_asc&limit=50")
            self.assertEqual(res_az.status_code, 200)
            titles_az = [c["title"] for c in res_az.json()["conversations"]]
            self.assertEqual(titles_az, sorted(titles_az, key=lambda s: s.lower()))
            self.assertEqual(titles_az[0], "Alpha SCIA Launch")
            self.assertEqual(titles_az[-1], "Zebra Project Planning")

            # Verify Z -> A sorting
            res_za = client.get("/api/v2/conversations?sort=title_desc&limit=50")
            titles_za = [c["title"] for c in res_za.json()["conversations"]]
            self.assertEqual(titles_za, list(reversed(titles_az)))

    def test_archive_inventory_exact_counts_narration_reset_labels_and_persisted_model_attribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(data_dir=pathlib.Path(tmp), mode="local")
            client = TestClient(app)
            ws_id = client.get("/api/v2/session").json()["session"]["workspace_id"]
            # Import 15 conversations where 12 discuss SCIA (>10 search cap)
            batch = []
            for i in range(12):
                batch.append(
                    {
                        "title": f"SCIA Milestone {i + 1}",
                        "platform": "chatgpt" if i % 2 == 0 else "codex",
                        "created_at": f"2026-11-{i + 1:02d}T12:00:00Z",
                        "messages": [{"role": "user", "content": f"Working on SCIA MIKH Factory step {i + 1}"}],
                    }
                )
            for i in range(3):
                batch.append(
                    {
                        "title": f"ATMOSPHYRE Strategy {i + 1}",
                        "platform": "claude",
                        "created_at": f"2026-11-{i + 15:02d}T12:00:00Z",
                        "messages": [{"role": "user", "content": f"ATMOSPHYRE music venue planning {i + 1}"}],
                    }
                )
            app.state.runtime.repo.import_conversations(ws_id, batch)

            step_counter = {"n": 0}
            captured_tool_results: list[str] = []

            def fake_stream(route, messages, tools, caller="workspace_stream"):
                step_counter["n"] += 1
                if step_counter["n"] == 1:
                    # Simulate noisy narration BEFORE tool call — must be reset and excluded from final answer!
                    yield GatewayEvent(kind="delta", text="Let me tally your archive with a tool call:")
                    yield GatewayEvent(
                        kind="tool_call",
                        tool_call=ToolCall(
                            id="inv_1",
                            name="archive_inventory",
                            arguments={"terms": ["SCIA", "ATMOSPHYRE"]},
                        ),
                    )
                    yield GatewayEvent(
                        kind="done",
                        prompt_tokens=100,
                        completion_tokens=20,
                        cost_usd=0.0005,
                        model="google/gemini-4-neon",
                    )
                else:
                    # Capture what the tool returned so we can assert exact 12/15 count
                    for m in messages:
                        if "TOOL RESULT (archive_inventory" in str(m.get("content", "")):
                            captured_tool_results.append(str(m["content"]))
                    yield GatewayEvent(kind="delta", text="Across all 15 conversations, **SCIA** leads with 12 threads.")
                    yield GatewayEvent(
                        kind="done",
                        prompt_tokens=250,
                        completion_tokens=40,
                        cost_usd=0.0012,
                        model="google/gemini-4-neon",
                    )

            app.state.runtime.gateway.stream_chat = fake_stream
            resp = client.post(
                "/api/v2/work/stream",
                json={
                    "prompt": "what project is discuseed the most in my archieve",
                    "provider": "ollama",
                    "model": "qwen2.5:7b",
                    "billed": "platform",
                },
            )
            self.assertEqual(resp.status_code, 200)
            body = resp.text

            # 1. Verify archive_inventory returned exact count 12 for SCIA (NOT capped at 10)
            self.assertTrue(captured_tool_results, "archive_inventory result must be passed to model")
            self.assertIn('"total_conversations": 15', captured_tool_results[0])
            self.assertIn('"term": "SCIA", "exact_conversation_count": 12', captured_tool_results[0])
            self.assertIn('"term": "ATMOSPHYRE", "exact_conversation_count": 3', captured_tool_results[0])

            # 2. Verify reset_draft SSE event was emitted and descriptive tool label was emitted
            self.assertIn("event: reset_draft", body)
            self.assertIn("Analyzed archive", body)
            self.assertIn("15 chats", body)

            # 3. Parse session_id and verify persisted assistant turn has clean content + real model attribution
            session_id = ""
            for frame in body.split("\n\n"):
                if "event: session" in frame:
                    for ln in frame.splitlines():
                        if ln.startswith("data:"):
                            session_id = json.loads(ln[5:].strip())["session_id"]
            self.assertTrue(session_id)

            sess = client.get(f"/api/v2/work/sessions/{session_id}").json()
            assistant_turns = [t for t in sess["turns"] if t["role"] == "assistant"]
            self.assertEqual(len(assistant_turns), 1)
            turn = assistant_turns[0]
            self.assertNotIn("Let me tally", turn["content"])
            self.assertIn("SCIA", turn["content"])
            self.assertEqual(turn["usage"]["model"], "google/gemini-4-neon")
            self.assertEqual(turn["tool_trace"][0]["tool"], "archive_inventory")
            self.assertIn("15 chats", turn["tool_trace"][0]["label"])


if __name__ == "__main__":
    unittest.main()
