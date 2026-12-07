"""Phase 2 tests: FastAPI control plane, SSE streaming, async worker, ModelGatewayV2, and RBAC."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

import archive_store
import auth_store
import companion_jobs
import companion_pairing
from model_invoke import ModelCallError
from scia_api.app import create_app
from scia_api.model_gateway_v2 import (
    GatewayEvent,
    ModelGatewayV2,
    ModelRoute,
    ToolCall,
    build_provider_request,
)
from support import remove_temp


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_event = "message"
    for line in raw_text.splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data = json.loads(line.split(":", 1)[1].strip())
            events.append((cur_event, data))
            cur_event = "message"
    return events


class ModelGatewayV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(archive_store, "DB_PATH", Path(self.temp.name) / "archive.db")
        self.db_patch.start()

    def tearDown(self):
        self.db_patch.stop()
        remove_temp(self.temp)

    def test_provider_request_shapes_and_key_never_in_gemini_url(self):
        tools = [{"name": "search_archive", "description": "Search", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}}}]
        msgs = [{"role": "system", "content": "Be concise."}, {"role": "user", "content": "Hello"}]

        url_g, hdrs_g, body_g = build_provider_request(ModelRoute(provider="gemini", model="gemini-2.5-pro", api_key="GEM-SECRET-KEY"), msgs, tools)
        self.assertNotIn("GEM-SECRET-KEY", url_g)
        self.assertEqual(hdrs_g["x-goog-api-key"], "GEM-SECRET-KEY")
        self.assertIn("functionDeclarations", body_g["tools"][0])

        url_a, hdrs_a, body_a = build_provider_request(ModelRoute(provider="anthropic", model="claude-sonnet-4-5", api_key="ANT-SECRET"), msgs, tools)
        self.assertTrue(url_a.endswith("/v1/messages"))
        self.assertEqual(hdrs_a["x-api-key"], "ANT-SECRET")
        self.assertEqual(body_a["tools"][0]["name"], "search_archive")

        url_o, hdrs_o, body_o = build_provider_request(ModelRoute(provider="openai", model="gpt-4.1", api_key="OAI-SECRET"), msgs, tools)
        self.assertTrue(url_o.endswith("/v1/chat/completions"))
        self.assertEqual(hdrs_o["Authorization"], "Bearer OAI-SECRET")
        self.assertEqual(body_o["tools"][0]["function"]["name"], "search_archive")

        url_l, _hdrs_l, body_l = build_provider_request(ModelRoute(provider="ollama", model="qwen2.5:7b"), msgs, tools)
        self.assertTrue(url_l.endswith("/api/chat"))
        self.assertEqual(body_l["tools"][0]["function"]["name"], "search_archive")

    def test_spend_ledger_killswitch_budget_and_byok_bypass(self):
        def fake_transport(route, messages, tools):
            yield GatewayEvent(kind="delta", text="Hello ")
            yield GatewayEvent(kind="delta", text="world")
            yield GatewayEvent(kind="done", prompt_tokens=100, completion_tokens=50)

        # Managed call reserves and settles spend cleanly
        gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: False, transport_fn=fake_transport)
        events = list(gw.stream_chat(ModelRoute(provider="openai", model="gpt-4.1", api_key="k", billed="platform"), [{"role": "user", "content": "hi"}]))
        self.assertEqual("".join(e.text for e in events if e.kind == "delta"), "Hello world")
        self.assertEqual(events[-1].kind, "done")
        self.assertGreater(events[-1].cost_usd, 0.0)

        # Budget cap blocks managed call, while BYOK own_key still succeeds
        tight_gw = ModelGatewayV2(monthly_budget_usd=0.0001, kill_switch_fn=lambda: False, transport_fn=fake_transport)
        with self.assertRaises(ModelCallError):
            list(tight_gw.stream_chat(ModelRoute(provider="openai", model="gpt-4.1", api_key="k", billed="platform"), [{"role": "user", "content": "hi"}]))
        byok_events = list(tight_gw.stream_chat(ModelRoute(provider="openai", model="gpt-4.1", api_key="user-k", billed="own_key"), [{"role": "user", "content": "hi"}]))
        self.assertEqual(byok_events[-1].kind, "done")

        # Kill switch stops outbound calls immediately
        killed_gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: True, transport_fn=fake_transport)
        with self.assertRaises(ModelCallError):
            list(killed_gw.stream_chat(ModelRoute(provider="ollama", model="qwen2.5:7b", billed="own_key"), [{"role": "user", "content": "hi"}]))


class FastAPIControlPlaneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patches = [
            patch.object(archive_store, "DB_PATH", self.root / "legacy_archive.db"),
            patch.object(companion_jobs, "DB_PATH", self.root / "companion_jobs.db"),
            patch.object(companion_pairing, "DB_PATH", self.root / "companion_pairing.db"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        remove_temp(self.temp)

    def test_local_mode_s1_guard_async_import_pass2_quarantine_and_sse(self):
        app = create_app(mode="local", data_dir=self.root / "data", companion_enabled=True)
        with TestClient(app) as client:
            # S1 loopback Host and cross-origin checks
            self.assertEqual(client.get("/api/v2/health", headers={"Host": "evil.example:8476"}).status_code, 403)
            self.assertEqual(
                client.get("/api/v2/health", headers={"Host": "127.0.0.1:8476", "Origin": "https://evil.example"}).status_code,
                403,
            )
            ok = client.get("/api/v2/session", headers={"Host": "127.0.0.1:8476", "Origin": "http://127.0.0.1:8476"})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.headers.get("x-frame-options"), "DENY")
            self.assertEqual(ok.headers.get("cache-control"), "no-store")
            self.assertTrue(ok.json()["session"]["authenticated"])
            self.assertEqual(ok.json()["session"]["workspace_id"], "local")

            # Runner catalog lists permissive open-source runners
            runners = {r["id"] for r in client.get("/api/v2/runners").json()["runners"]}
            self.assertTrue({"builtin", "opencode", "goose", "openmausbot", "hosted_sandbox"} <= runners)

            # Async JSON archive upload with 1 readable + 1 broken conversation
            export = [
                {"id": "c1", "title": "Pricing Architecture", "messages": [
                    {"role": "user", "content": "We decided to keep local mode free and unify archive search."}
                ]},
                {"id": "c2", "title": "Broken Empty Thread", "messages": []},
            ]
            queued = client.post(
                "/api/v2/imports/json",
                files={"file": ("export.json", json.dumps(export).encode("utf-8"), "application/json")},
            )
            self.assertEqual(queued.status_code, 202)
            job_id = queued.json()["job_id"]

            # Wait for background worker completion
            job = None
            for _ in range(50):
                job = client.get(f"/api/v2/imports/jobs/{job_id}").json()
                if job["status"] in {"completed", "failed"}:
                    break
                time.sleep(0.05)
            self.assertEqual(job["status"], "completed")
            self.assertEqual(job["result"]["coverage"]["status"], "partial")
            self.assertEqual(job["result"]["coverage"]["unreadable_count"], 1)

            # Fast FTS5 search & honest overview
            listed = client.get("/api/v2/conversations", params={"q": "unify archive"}).json()
            self.assertEqual(listed["total"], 1)
            conv_id = listed["conversations"][0]["id"]

            # Source blob integrity download
            src_id = job["result"]["source_file_id"]
            self.assertEqual(client.get(f"/api/v2/sources/{src_id}").status_code, 200)

            # Pass-2 span verification accepts verbatim quotes and quarantines hallucinations
            def fake_pass2(_conv):
                return [
                    {
                        "message_ordinal": 0,
                        "kind": "decision",
                        "title": "Keep local free",
                        "interpretation": "Local mode remains free.",
                        "exact_quote": "keep local mode free and unify archive search",
                    },
                    {
                        "message_ordinal": 0,
                        "kind": "decision",
                        "title": "Hallucinated claim",
                        "interpretation": "Made up.",
                        "exact_quote": "this sentence never existed anywhere",
                    },
                ]

            analysis = app.state.runtime.worker.run_two_pass_analysis("local", pass2_extractor=fake_pass2)
            self.assertEqual(analysis["pass2_accepted"], 1)
            self.assertEqual(analysis["pass2_quarantined"], 1)

            # Replay SSE events on /api/v2/events
            sse_resp = client.get("/api/v2/events", params={"replay": 5, "max_events": 2})
            self.assertEqual(sse_resp.status_code, 200)
            parsed_sse = _parse_sse(sse_resp.text)
            self.assertEqual(parsed_sse[0][0], "connected")
            self.assertGreaterEqual(len(parsed_sse), 2)

            # Pluggable companion job endpoint requires paired device, supports OpenCode under governed scope, and fail-closes unauthorized project_sandbox
            pair_req = client.post("/api/v2/companion/pair/request").json()
            paired = client.post("/api/v2/companion/pair/claim", json={"code": pair_req["code"], "name": "Test PC"}).json()
            oc = client.post("/api/v2/companion/jobs", json={
                "device_id": paired["device_id"],
                "conversation_id": conv_id,
                "prompt": "Build migration script",
                "runner": "opencode",
                "capability_scope": "archive_read_draft",
            })
            self.assertEqual(oc.status_code, 201)
            self.assertEqual(oc.json()["job"]["runner"], "opencode")
            sandbox_denied = client.post("/api/v2/companion/jobs", json={
                "device_id": paired["device_id"],
                "conversation_id": conv_id,
                "prompt": "Try unapproved sandbox on default archive_analyst profile",
                "runner": "opencode",
                "capability_scope": "project_sandbox",
            })
            self.assertEqual(sandbox_denied.status_code, 400)
            bad = client.post("/api/v2/companion/jobs", json={
                "device_id": paired["device_id"],
                "conversation_id": conv_id,
                "prompt": "Try sandbox on openmausbot",
                "runner": "openmausbot",
                "capability_scope": "project_sandbox",
            })
            self.assertEqual(bad.status_code, 400)

    def test_streaming_work_agent_executes_tools_cites_sources_and_respects_tool_mode(self):
        step_counter = {"n": 0}

        def scripted_transport(route, messages, tools):
            step_counter["n"] += 1
            if step_counter["n"] == 1:
                yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="c1", name="search_archive", arguments={"query": "roadmap"}))
                yield GatewayEvent(kind="done", prompt_tokens=40, completion_tokens=15)
            elif step_counter["n"] == 2:
                # Extract conversation_id from previous tool result
                last = messages[-1]["content"]
                conv_id = json.loads(last.split("\n", 1)[1])["results"][0]["conversation_id"]
                yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="c2", name="read_conversation", arguments={"conversation_id": conv_id}))
                yield GatewayEvent(kind="done", prompt_tokens=60, completion_tokens=20)
            elif step_counter["n"] == 3:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="c3",
                        name="draft_artifact",
                        arguments={"title": "Q4 Roadmap Draft", "kind": "plan", "content_md": "# Q4 Plan\nShip unified store."},
                    ),
                )
                yield GatewayEvent(kind="done", prompt_tokens=80, completion_tokens=30)
            else:
                yield GatewayEvent(kind="delta", text="Saved ")
                yield GatewayEvent(kind="delta", text="your draft.")
                yield GatewayEvent(kind="done", prompt_tokens=50, completion_tokens=10)

        gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: False, transport_fn=scripted_transport)
        app = create_app(mode="local", data_dir=self.root / "stream_data", gateway=gw)
        with TestClient(app) as client:
            app.state.runtime.repo.import_conversations(
                "local",
                [{"title": "Q4 Roadmap", "platform": "claude", "messages": [{"role": "user", "content": "Roadmap priority: ship unified store."}]}],
            )
            resp = client.post("/api/v2/work/stream", json={
                "prompt": "Read my roadmap and draft a plan",
                "provider": "ollama",
                "model": "qwen2.5:7b",
                "tool_mode": "draft_and_propose",
            })
            self.assertEqual(resp.status_code, 200)
            events = _parse_sse(resp.text)
            kinds = [k for k, _ in events]
            self.assertIn("tool_call", kinds)
            self.assertIn("draft_created", kinds)
            self.assertIn("delta", kinds)
            self.assertEqual(kinds[-1], "done")
            done_payload = events[-1][1]
            self.assertEqual(len(done_payload["sources"]), 1)
            self.assertEqual(done_payload["sources"][0]["title"], "Q4 Roadmap")
            self.assertEqual(len(done_payload["drafts"]), 1)
            self.assertEqual(done_payload["drafts"][0]["evidence_manifest"][0]["title"], "Q4 Roadmap")

            # Verify read_only mode refuses draft_artifact even if model attempts it
            step_counter["n"] = 2  # jumps straight to draft_artifact attempt on step 3
            ro_resp = client.post("/api/v2/work/stream", json={
                "prompt": "Just summarize",
                "provider": "ollama",
                "model": "qwen2.5:7b",
                "tool_mode": "read_only",
            })
            ro_events = _parse_sse(ro_resp.text)
            self.assertNotIn("draft_created", [k for k, _ in ro_events])
            tool_res = [p for k, p in ro_events if k == "tool_result"][0]
            self.assertFalse(tool_res["ok"])

    def test_hosted_session_bootstrap_rbac_and_tenant_isolation(self):
        app = create_app(mode="hosted", public_origin="https://seedreflections.com", data_dir=self.root / "hosted")
        fake_users = {
            "tok-owner-a": {"id": "u-a", "workspace_id": "ws-a", "role": "owner", "plan": "pro", "email": "a@example.test", "name": "Owner A"},
            "tok-viewer-a": {"id": "u-va", "workspace_id": "ws-a", "role": "viewer", "plan": "pro", "email": "va@example.test", "name": "Viewer A"},
            "tok-owner-b": {"id": "u-b", "workspace_id": "ws-b", "role": "owner", "plan": "free", "email": "b@example.test", "name": "Owner B"},
        }
        with patch.object(auth_store, "authenticate", side_effect=lambda t: fake_users.get(t)):
            with TestClient(app) as client:
                # Unauthenticated /session returns 200 (authenticated=False) instead of 401 burst
                boot = client.get("/api/v2/session")
                self.assertEqual(boot.status_code, 200)
                self.assertFalse(boot.json()["session"]["authenticated"])
                # Protected routes still return 401 when unauthenticated
                self.assertEqual(client.get("/api/v2/conversations").status_code, 401)

                # Owner A creates artifact; Viewer A can read it (200) but cannot mutate (403); Owner B gets 404
                created = client.post(
                    "/api/v2/artifacts",
                    headers={"Authorization": "Bearer tok-owner-a"},
                    json={"kind": "brief", "title": "Secret Brief", "content_md": "# Confidential"},
                )
                self.assertEqual(created.status_code, 201)
                art_id = created.json()["artifact"]["id"]

                self.assertEqual(
                    client.get(f"/api/v2/artifacts/{art_id}", headers={"Authorization": "Bearer tok-viewer-a"}).status_code,
                    200,
                )
                self.assertEqual(
                    client.put(
                        f"/api/v2/artifacts/{art_id}",
                        headers={"Authorization": "Bearer tok-viewer-a"},
                        json={"title": "Hacked", "content_md": "nope"},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    client.get(f"/api/v2/artifacts/{art_id}", headers={"Authorization": "Bearer tok-owner-b"}).status_code,
                    404,
                )


if __name__ == "__main__":
    unittest.main()
