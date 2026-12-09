"""End-to-end verification tests for Real Isolated Projects:
- One-click project creation with bulk match_query assignment
- Strict GET /api/v2/conversations?project_id=... filtering
- Custom per-project instructions injected into system prompt
- Strict AI isolation inside /api/v2/work/stream:
  * archive_inventory scoped strictly to project sources
  * search_archive cannot see conversations outside the active project
  * read_conversation refuses conversation IDs outside the active project
  * remember_note scopes notes to project:{project_id}
  * work sessions filter strictly by project_id
- Removing a source from a project never deletes it from the main archive
"""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import workspace_store
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ToolCall


class IsolatedProjectsTests(unittest.TestCase):
    def test_strict_project_isolation_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws_db = pathlib.Path(tmp) / "workspace.db"
            with patch.object(workspace_store, "DB_PATH", ws_db):
                app = create_app(data_dir=pathlib.Path(tmp), mode="local")
                client = TestClient(app)
                ws_id = client.get("/api/v2/session").json()["session"]["workspace_id"]

                # Import 3 SCIA chats + 2 ATMOSPHYRE chats
                convs = [
                    {"title": "SCIA Blueprint 1", "platform": "antigravity_docs", "messages": [{"role": "user", "content": "SCIA 79-section factory blueprint"}]},
                    {"title": "SCIA Blueprint 2", "platform": "codex", "messages": [{"role": "user", "content": "SCIA compliance engine tests"}]},
                    {"title": "SCIA Blueprint 3", "platform": "chatgpt", "messages": [{"role": "user", "content": "SCIA go-to-market plan"}]},
                    {"title": "ATMOSPHYRE Secret Launch", "platform": "claude", "messages": [{"role": "user", "content": "ATMOSPHYRE secret VIP nightlife budget $999,000"}]},
                    {"title": "ATMOSPHYRE Venue Contract", "platform": "gmail", "messages": [{"role": "user", "content": "ATMOSPHYRE lease terms"}]},
                ]
                app.state.runtime.repo.import_conversations(ws_id, convs)

                all_convs = client.get("/api/v2/conversations?limit=50").json()["conversations"]
                self.assertEqual(len(all_convs), 5)
                atmo_cid = next(c["id"] for c in all_convs if "ATMOSPHYRE" in c["title"])
                scia_cids = [c["id"] for c in all_convs if "SCIA" in c["title"]]
                self.assertEqual(len(scia_cids), 3)

                # 1. Create isolated SCIA project with auto-pull match_query="SCIA" + custom rules
                created = client.post(
                    "/api/v2/projects/isolated",
                    json={
                        "name": "SCIA MIKH Factory",
                        "description": "Strict SCIA engineering project",
                        "instructions": "ALWAYS reference 79-section SCIA governance rules.",
                        "match_query": "SCIA",
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                scia_proj = created.json()["project"]
                scia_pid = scia_proj["project_id"]
                self.assertEqual(created.json()["assigned"], 3)

                # 2. Verify GET /api/v2/conversations?project_id=... strictly isolates to SCIA only
                scoped_convs = client.get(f"/api/v2/conversations?project_id={scia_pid}").json()
                self.assertEqual(scoped_convs["total"], 3)
                self.assertTrue(all("SCIA" in c["title"] for c in scoped_convs["conversations"]))

                # 3. Update standing instructions via PUT
                put_instr = client.put(
                    f"/api/v2/projects/{scia_pid}/instructions",
                    json={"instructions": "STRICT_SCIA_RULE: Cite 79-section specs only."},
                )
                self.assertEqual(put_instr.status_code, 200)

                # 4. Run Workspace AI turn INSIDE SCIA project and attempt cross-project reads/searches!
                step_num = {"n": 0}
                captured_system: list[str] = []
                captured_tool_msgs: list[str] = []

                def fake_stream(route, messages, tools, caller="workspace_stream"):
                    step_num["n"] += 1
                    if step_num["n"] == 1:
                        captured_system.append(str(messages[0]["content"]))
                        yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="t1", name="archive_inventory", arguments={}))
                        yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="t2", name="search_archive", arguments={"query": "ATMOSPHYRE"}))
                        yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="t3", name="read_conversation", arguments={"conversation_id": atmo_cid}))
                        yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="t4", name="remember_note", arguments={"key": "scia_rule", "content": "Ship Phase 1 first"}))
                        yield GatewayEvent(kind="done", prompt_tokens=50, completion_tokens=20, cost_usd=0.0001, model="google/gemini-4-neon")
                    else:
                        for m in messages:
                            c = str(m.get("content", ""))
                            if c.startswith("TOOL RESULT"):
                                captured_tool_msgs.append(c)
                        yield GatewayEvent(kind="delta", text="SCIA project has 3 isolated sources.")
                        yield GatewayEvent(kind="done", prompt_tokens=100, completion_tokens=25, cost_usd=0.0002, model="google/gemini-4-neon")

                app.state.runtime.gateway.stream_chat = fake_stream
                stream_resp = client.post(
                    "/api/v2/work/stream",
                    json={
                        "prompt": "Summarize this project",
                        "project_id": scia_pid,
                        "provider": "ollama",
                        "model": "qwen2.5:7b",
                        "billed": "platform",
                    },
                )
                self.assertEqual(stream_resp.status_code, 200)
                self.assertIn("Isolated project: SCIA MIKH Factory (3 sources)", stream_resp.text)

                # System prompt must contain project isolation banner & custom instructions
                self.assertIn("PROJECT ISOLATION MODE", captured_system[0])
                self.assertIn("STRICT_SCIA_RULE", captured_system[0])

                # Tool results must prove ZERO cross-project bleed!
                joined_tools = "\n".join(captured_tool_msgs)
                self.assertIn('"total_conversations": 3', joined_tools)
                self.assertIn('"total_matches": 0', joined_tools)  # search_archive("ATMOSPHYRE") == 0!
                self.assertIn("outside the active isolated project", joined_tools)  # read_conversation(atmo_cid) blocked!

                # Memory note must be tagged strictly under project:{scia_pid}
                notes = app.state.runtime.memory_store.list_notes(ws_id)
                self.assertTrue(any(n["category"] == f"project:{scia_pid}" and n["note_key"] == "scia_rule" for n in notes))

                # Sessions filtered by project_id returns SCIA thread, NOT when filtered by another project
                scia_sessions = client.get(f"/api/v2/work/sessions?project_id={scia_pid}").json()["sessions"]
                self.assertEqual(len(scia_sessions), 1)
                other_sessions = client.get("/api/v2/work/sessions?project_id=proj_other").json()["sessions"]
                self.assertEqual(len(other_sessions), 0)

                # 5. Removing a conversation from the project does NOT delete it from the main archive
                rem = client.delete(f"/api/v2/projects/{scia_pid}/conversations/{scia_cids[0]}")
                self.assertEqual(rem.status_code, 200)
                self.assertEqual(rem.json()["conversation_count"], 2)
                self.assertEqual(client.get("/api/v2/conversations?limit=50").json()["total"], 5)


if __name__ == "__main__":
    unittest.main()
