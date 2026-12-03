"""Phase 6 tests: Unified single-server serving (full platform + SeedBridge + Antigravity-style Agentic Workspace)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

import archive_store
import workspace_store
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall
from support import remove_temp

ROOT = Path(__file__).resolve().parents[1]


class _StubWorkspaceGateway(ModelGatewayV2):
    def __init__(self):
        super().__init__(monthly_budget_usd=50.0)
        self.seen_messages: list[list[dict]] = []

    def stream_chat(self, route, messages, tools=None, *, caller="workspace_stream"):
        self.seen_messages.append(list(messages))
        if len(self.seen_messages) == 1:
            yield GatewayEvent(
                kind="tool_call",
                tool_call=ToolCall(
                    id="tc-draft-1",
                    name="draft_artifact",
                    arguments={
                        "kind": "plan",
                        "title": "SeedBridge Action Plan",
                        "content_md": "# Action Plan\n\n- Grounded in SeedBridge source.\n",
                    },
                ),
            )
            yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=30, cost_usd=0.0)
            return
        yield GatewayEvent(kind="delta", text="Drafted your **SeedBridge Action Plan** from the attached source.")
        yield GatewayEvent(kind="done", prompt_tokens=160, completion_tokens=22, cost_usd=0.0)


class UnifiedPlatformAndWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.archive_patch = patch.object(archive_store, "DB_PATH", self.root / "legacy_archive.db")
        self.ws_patch = patch.object(workspace_store, "DB_PATH", self.root / "legacy_workspace.db")
        self.archive_patch.start()
        self.ws_patch.start()
        archive_store.initialize()

    def tearDown(self):
        self.archive_patch.stop()
        self.ws_patch.stop()
        remove_temp(self.temp)

    def test_unified_server_serves_full_platform_seedbridge_and_agent_workspace_assets(self):
        embed_css = (ROOT / "web" / "src" / "embed" / "agent-workspace.css").read_text(encoding="utf-8")
        self.assertEqual(embed_css.count("!important"), 0)

        app = create_app(
            mode="local",
            data_dir=self.root / "data",
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        with TestClient(app) as client:
            # 1. Public front page & consumer dashboard served cleanly
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("text/html", home.headers["content-type"])
            self.assertIn("Seed", home.text)

            consumer = client.get("/consumer")
            self.assertEqual(consumer.status_code, 200)
            self.assertIn('id="workspace-agent-root"', consumer.text)
            self.assertIn("SeedBridge", consumer.text)

            # 2. Embedded Antigravity-style Agentic Workspace bundle served cleanly
            js = client.get("/assets/agent-workspace.js")
            css = client.get("/assets/agent-workspace.css")
            self.assertEqual(js.status_code, 200)
            self.assertEqual(css.status_code, 200)
            self.assertIn("SeedAgentWorkspace", js.text)

            # 3. Capabilities, SeedBridge, Connectors, Tools, Settings all return 200 in local mode
            caps = client.get("/api/v2/capabilities").json()
            self.assertTrue(caps["agent_workspace"])
            self.assertTrue(caps["seedbridge"])
            self.assertTrue(caps["streaming_sse"])

            sb = client.get("/api/v2/seedbridge")
            self.assertEqual(sb.status_code, 200)
            self.assertEqual(sb.json().get("name"), "SeedBridge")

            conn = client.get("/api/v2/connectors")
            self.assertEqual(conn.status_code, 200)
            conn_data = conn.json()
            self.assertIn("seedbridge_connectors", conn_data)
            self.assertIn("discovered", conn_data)
            self.assertFalse(conn_data["desktop_bridge_required"])
            self.assertIn("google_drive", {c["provider_id"] for c in conn_data["connectors"]})

            self.assertEqual(client.get("/api/v2/tools").status_code, 200)
            self.assertEqual(client.get("/api/v2/workspace").status_code, 200)
            self.assertEqual(client.get("/api/v2/settings").status_code, 200)
            self.assertEqual(client.get("/api/v2/models").status_code, 200)

    def test_seedbridge_imported_conversation_flows_into_agent_workspace_and_syncs_artifacts(self):
        # Simulate importing a conversation via SeedBridge / Library Upload into archive_store
        export_payload = json.dumps(
            [
                {
                    "id": "sb-conv-001",
                    "title": "SeedBridge Architecture Notes",
                    "create_time": 1730000000,
                    "mapping": {
                        "m1": {
                            "message": {
                                "author": {"role": "user"},
                                "content": {"parts": ["We must preserve SeedBridge local folder sync and add an uncluttered workspace."]},
                            }
                        },
                        "m2": {
                            "message": {
                                "author": {"role": "assistant"},
                                "content": {"parts": ["Agreed. Keep SeedBridge read-only and attach sources directly in Workspace."]},
                            }
                        },
                    },
                }
            ]
        ).encode("utf-8")
        archive_store.import_json(export_payload, "seedbridge-export.json")

        gw = _StubWorkspaceGateway()
        app = create_app(
            mode="local",
            data_dir=self.root / "data",
            gateway=gw,
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        with TestClient(app) as client:
            # Conversation imported into legacy archive_store is immediately visible via /api/v2/conversations
            convs = client.get("/api/v2/conversations").json()
            self.assertGreaterEqual(convs["total"], 1)
            cid = convs["conversations"][0]["conversation_id"]
            self.assertEqual(convs["conversations"][0]["title"], "SeedBridge Architecture Notes")

            # Extract an uploaded markdown attachment for the composer
            attach_resp = client.post(
                "/api/v2/work/extract-attachment",
                files={"file": ("notes.md", b"# Goals\nKeep SeedBridge intact.\n", "text/markdown")},
            )
            self.assertEqual(attach_resp.status_code, 200)
            attached_file = attach_resp.json()
            self.assertIn("Keep SeedBridge intact", attached_file["text"])

            # Stream a Workspace turn attaching BOTH the SeedBridge conversation and the uploaded note
            stream_resp = client.post(
                "/api/v2/work/stream",
                json={
                    "prompt": "Draft an action plan from this SeedBridge conversation and note.",
                    "provider": "ollama",
                    "model": "qwen2.5:7b",
                    "tool_mode": "draft_and_propose",
                    "attached_conversation_ids": [cid],
                    "attached_files": [attached_file],
                },
            )
            self.assertEqual(stream_resp.status_code, 200)
            body = stream_resp.text
            self.assertIn("event: step", body)
            self.assertIn("event: draft_created", body)
            self.assertIn("event: delta", body)
            self.assertIn("event: done", body)

            # Verify the attached SeedBridge conversation text was injected into the model context
            first_user_msg = gw.seen_messages[0][-1]["content"]
            self.assertIn("SeedBridge Architecture Notes", first_user_msg)
            self.assertIn("Keep SeedBridge intact", first_user_msg)

            # Verify the drafted artifact appears in /api/v2/artifacts AND /api/v2/artifacts/{id}/export
            arts = client.get("/api/v2/artifacts").json()["artifacts"]
            self.assertTrue(any(a["title"] == "SeedBridge Action Plan" for a in arts))
            plan = next(a for a in arts if a["title"] == "SeedBridge Action Plan")
            exp = client.get(f"/api/v2/artifacts/{plan['artifact_id']}/export")
            self.assertEqual(exp.status_code, 200)
            self.assertIn("# SeedBridge Action Plan", exp.json()["markdown"])

            # Verify session list & delete lifecycle
            sessions = client.get("/api/v2/work/sessions").json()["sessions"]
            self.assertEqual(len(sessions), 1)
            del_resp = client.delete(f"/api/v2/work/sessions/{sessions[0]['id']}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertTrue(del_resp.json()["deleted"])

    def test_model_options_separates_seedreflections_ai_platform_keys_from_user_keys(self):
        app = create_app(
            mode="local",
            data_dir=self.root / "data",
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        with (
            patch.dict(os.environ, {"GEMINI_API_KEY": "PLATFORM_SECRET_SHOULD_NOT_LEAK"}, clear=False),
            patch("scia_api.model_gateway_v2.secret_store.get_credential", return_value=""),
        ):
            with TestClient(app) as client:
                resp = client.get("/api/v2/work/model-options")
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertNotIn("PLATFORM_SECRET_SHOULD_NOT_LEAK", json.dumps(data))
                self.assertEqual(data["platform_ai"]["label"], "Use SeedReflections AI")
                self.assertTrue(data["platform_ai"]["cloud_configured"])
                self.assertEqual(data["platform_ai"]["default_provider"], "gemini")
                self.assertEqual(data["own_key"]["label"], "Use my own model account")
                self.assertFalse(data["own_key"]["any_connected"])
                self.assertIn("does not import past chats", data["connection_note"])
                # Strict isolation: platform key resolves for platform, never for own_key
                gw = app.state.runtime.gateway
                self.assertEqual(gw.resolve_platform_key("gemini"), "PLATFORM_SECRET_SHOULD_NOT_LEAK")
                self.assertEqual(gw.resolve_workspace_key("local", "gemini"), "")


if __name__ == "__main__":
    unittest.main()
