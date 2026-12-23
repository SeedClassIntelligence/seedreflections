"""Regression tests for deterministic verbatim message compilation & upgraded Prompt Engine."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import archive_store
import companion_pairing
import tenant_archive_store
import workspace_store
from scia_api import archive_bridge
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall
from scia_api.routers import work as work_router

ROOT = Path(__file__).resolve().parents[1]


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur = "message"
    for line in raw.splitlines():
        if line.startswith("event:"):
            cur = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            try:
                events.append((cur, json.loads(line.split(":", 1)[1].strip())))
            except ValueError:
                pass
    return events


class VerbatimCompilerAndPromptsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sr_verbatim_"))
        self._orig_archive_db = archive_store.DB_PATH
        self._orig_tenant_db = tenant_archive_store.DB_PATH
        self._orig_ws_db = workspace_store.DB_PATH
        self._orig_pair_db = companion_pairing.DB_PATH
        db_file = self.tmp / "archive.db"
        archive_store.DB_PATH = db_file
        tenant_archive_store.DB_PATH = db_file
        workspace_store.DB_PATH = self.tmp / "workspaces.db"
        companion_pairing.DB_PATH = self.tmp / "companion_pairing.db"
        archive_store.initialize()
        tenant_archive_store.initialize()

    def tearDown(self) -> None:
        archive_store.DB_PATH = self._orig_archive_db
        tenant_archive_store.DB_PATH = self._orig_tenant_db
        workspace_store.DB_PATH = self._orig_ws_db
        companion_pairing.DB_PATH = self._orig_pair_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_mikh_thread(self, rt) -> tuple[str, str]:
        msgs = []
        for pre in range(10):
            msgs.append({"role": "user" if pre % 2 == 0 else "assistant", "content": f"Preamble message {pre}"})
        for idx in range(1, 44):
            msgs.append({"role": "user", "content": f"Produce SF-{idx:02d} in full"})
            msgs.append(
                {
                    "role": "assistant",
                    "content": (
                        f"## SF-{idx:02d} — SeedFlow Methodology {idx}\n\n"
                        f"Exact verbatim body token `VERBATIM_MARKER_{idx:02d}` with zero compression.\n"
                        f"- Field A: Deterministic stage {idx}\n"
                        f"- Field B: Evidence lock {idx}"
                    ),
                }
            )
        imp = rt.repo.import_conversations(
            "local",
            [
                {"title": "MIKH", "source_platform": "chatgpt", "messages": msgs},
                {
                    "title": "Other Unrelated Chat",
                    "source_platform": "claude",
                    "messages": [
                        {"role": "user", "content": "Private topic"},
                        {"role": "assistant", "content": "Unrelated secret reply"},
                    ],
                },
            ],
            filename="mikh.json",
            platform="chatgpt",
        )
        return imp["conversation_ids"][0], imp["conversation_ids"][1]

    def test_originals_stream_read_and_reopen(self):
        from scia_api import evidence, topic_catalog
        app = create_app(mode="local", data_dir=self.tmp / "exact")
        rt = app.state.runtime
        client = TestClient(app)
        bodies = [f"# SF-{i:02d} — SeedFlow Methodology\nPosition: {i} of 43\n"
                  + "preserve **this** <script> ✓\r\n" * 40 + f"end-{i}  \n" for i in range(1,44)]
        rt.repo.import_conversations("local", [
            dict(title="MIKH", source_platform="chatgpt",
                 messages=[dict(role="assistant",content=b) for b in reversed(bodies)])
        ])
        rev = evidence.source_revision(rt,"local",topic_catalog.current_revision(rt,"local"))
        evidence.build(rt,"local",rev)
        prompt = "Give me all 43 full SeedFlow descriptions exactly as written"
        def ask(**kwargs):
            res = client.post("/api/v2/work/stream", json={"prompt":prompt, **kwargs})
            self.assertEqual(res.status_code, 200, res.text[:300])
            tag, payload = _parse_sse(res.text)[-1]
            self.assertEqual(tag,"done",payload)
            return payload
        with patch.object(ModelGatewayV2,"stream_chat",side_effect=AssertionError("provider called")):
            done = ask()
            sid = done["session_id"]
            src, = done["sources"]
            self.assertEqual(done["usage"]["cost_usd"],0)
            self.assertEqual(len(src["messages"]),43)
            self.assertEqual(ask(session_id=sid,prompt="Give them to me verbatim")["sources"],[src])
            self.assertFalse(ask(search_scope="attached_only",attached_conversation_ids=["other"])["sources"])
        saved = client.get("/api/v2/work/sessions/"+sid).json()
        self.assertEqual(saved["turns"][-1]["cited_sources"],[src])
        self.assertNotIn("preserve **this**",json.dumps(saved))
        req = dict(conversation_id=src["conversation_id"],**src["originals"])
        resp = client.post("/api/v2/work/originals",json=req)
        self.assertEqual(resp.status_code,200,resp.text[:200])
        self.assertEqual([x["body"] for x in resp.json()["documents"]],bodies)
        req["fingerprint"]="0"*64
        self.assertEqual(client.post("/api/v2/work/originals",json=req).status_code,409)

    def test_compile_conversation_messages_verbatim_and_http_routes(self) -> None:
        app = create_app(mode="local", data_dir=self.tmp / "app1")
        rt = app.state.runtime
        mikh_id, _ = self._seed_mikh_thread(rt)
        client = TestClient(app)

        # 1) Direct bridge call: Phase 1 = SF-01..SF-13 (assistant ordinals 11, 13, ..., 35)
        compiled = archive_bridge.compile_conversation_messages_verbatim(
            rt,
            "local",
            mikh_id,
            title="SeedFlow Phase 1 — Understand (SF-01 to SF-13)",
            ordinal_start=10,
            ordinal_end=35,
            role_filter="assistant",
        )
        self.assertEqual(compiled["compiled_count"], 13)
        self.assertEqual(compiled["ordinals"], list(range(11, 36, 2)))
        md = compiled["content_md"]
        for i in range(1, 14):
            self.assertIn(f"VERBATIM_MARKER_{i:02d}", md)
        self.assertNotIn("VERBATIM_MARKER_14", md)
        self.assertNotIn("Produce SF-01 in full", md)

        # Cross-workspace isolation
        with self.assertRaises(KeyError):
            archive_bridge.compile_conversation_messages_verbatim(
                rt,
                "ws_other_tenant",
                mikh_id,
                ordinal_start=10,
                ordinal_end=35,
            )

        # 2) HTTP POST compile-artifact (save as Workspace Artifact)
        resp = client.post(
            f"/api/v2/conversations/{mikh_id}/compile-artifact",
            json={
                "title": "SeedFlow Complete 43 Methodologies (SF-01 to SF-43)",
                "ordinal_start": 10,
                "ordinal_end": 95,
                "role": "assistant",
                "heading_filter": "SF-",
                "download": False,
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertTrue(data["saved"])
        self.assertTrue(data["verbatim"])
        self.assertEqual(data["compiled_count"], 43)
        self.assertEqual(len(data["ordinals"]), 43)

        stored = rt.repo.get_artifact("local", data["artifact_id"])
        self.assertIsNotNone(stored)
        self.assertIn("VERBATIM_MARKER_01", stored["content_md"])
        self.assertIn("VERBATIM_MARKER_43", stored["content_md"])

        # 2b) Assign compiled artifact to a Project via PATCH /api/v2/artifacts/{id}/project
        proj_resp = client.patch(
            f"/api/v2/artifacts/{data['artifact_id']}/project",
            json={"project_id": "proj_seedflow_43"},
        )
        self.assertEqual(proj_resp.status_code, 200, proj_resp.text)
        self.assertEqual(proj_resp.json()["artifact"].get("project_id"), "proj_seedflow_43")
        reloaded = rt.repo.get_artifact("local", data["artifact_id"])
        self.assertEqual(reloaded.get("project_id"), "proj_seedflow_43")

        # 3) HTTP POST compile-artifact (direct Markdown download)
        dl = client.post(
            f"/api/v2/conversations/{mikh_id}/compile-artifact",
            json={
                "title": "SeedFlow Phase 3 — Prepare",
                "ordinals": list(range(71, 96, 2)),
                "role": "assistant",
                "download": True,
            },
        )
        self.assertEqual(dl.status_code, 200, dl.text)
        self.assertIn("text/markdown", dl.headers.get("content-type", ""))
        self.assertIn("attachment; filename=", dl.headers.get("content-disposition", ""))
        self.assertIn("VERBATIM_MARKER_31", dl.text)
        self.assertIn("VERBATIM_MARKER_43", dl.text)
        self.assertNotIn("VERBATIM_MARKER_30", dl.text)

    def test_workspace_ai_tool_compiles_verbatim_and_respects_attached_only_lock(self) -> None:
        turns = {"n": 0}
        tool_results_seen: list[str] = []
        target_ids: dict[str, str] = {}

        def fake_transport(route, messages, tools):
            turns["n"] += 1
            if turns["n"] == 1:
                # Attempt 1: try compiling attached MIKH Phase 1 (should succeed!)
                # Attempt 2: try compiling unattached thread under attached_only lock (should be blocked!)
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="tc_compile_ok",
                        name="compile_messages_to_artifact",
                        arguments={
                            "conversation_id": target_ids["mikh"],
                            "title": "SeedFlow Phase 1 — Understand",
                            "ordinal_start": 10,
                            "ordinal_end": 35,
                            "role": "assistant",
                        },
                    ),
                )
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="tc_compile_blocked",
                        name="compile_messages_to_artifact",
                        arguments={
                            "conversation_id": target_ids["other"],
                            "title": "Should Be Blocked",
                            "ordinal_start": 0,
                            "ordinal_end": 2,
                        },
                    ),
                )
                yield GatewayEvent(kind="done", prompt_tokens=150, completion_tokens=40, cost_usd=0.0002, model="mock")
            else:
                for m in messages:
                    tool_results_seen.append(json.dumps(m, default=str))
                yield GatewayEvent(kind="delta", text="Compiled Phase 1 (SF-01 to SF-13) verbatim into Canvas.")
                yield GatewayEvent(kind="done", prompt_tokens=200, completion_tokens=30, cost_usd=0.0002, model="mock")

        gw = ModelGatewayV2(monthly_budget_usd=20.0, transport_fn=fake_transport)
        app = create_app(mode="local", data_dir=self.tmp / "app2", gateway=gw)
        rt = app.state.runtime
        mikh_id, other_id = self._seed_mikh_thread(rt)
        target_ids["mikh"] = mikh_id
        target_ids["other"] = other_id
        client = TestClient(app)

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test-key-1234567890"}):
            res = client.post(
                "/api/v2/work/stream",
                json={
                    "prompt": "Compile Phase 1 SF-01 to SF-13 verbatim into an artifact.",
                    "attached_conversation_ids": [mikh_id],
                    "search_scope": "attached_only",
                    "provider": "openrouter",
                    "model": "auto",
                    "billed": "platform",
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        events = _parse_sse(res.text)
        done_payload = next((p for k, p in events if k == "done"), None)
        self.assertIsNotNone(done_payload, events)
        drafts = done_payload.get("drafts") or []
        self.assertEqual(len(drafts), 1)
        self.assertTrue(any(k == "draft_created" for k, _ in events), events)
        art = rt.repo.get_artifact("local", drafts[0]["artifact_id"])
        self.assertIsNotNone(art)
        self.assertIn("VERBATIM_MARKER_01", art["content_md"])
        self.assertIn("VERBATIM_MARKER_13", art["content_md"])
        self.assertTrue(any("Thread-only lock is active" in s for s in tool_results_seen), tool_results_seen)

    def test_workspace_tool_registry_and_prompt_engine_upgrades(self) -> None:
        tool_names = [t["name"] for t in work_router.BASE_TOOLS]
        self.assertIn("compile_messages_to_artifact", tool_names)
        work_src = (ROOT / "scia_api/routers/work.py").read_text(encoding="utf-8")
        self.assertIn("VERBATIM COMPILATION RULE", work_src)
        self.assertIn("strict_attached_only and req_cid not in explicit_attached_ids", work_src)

        node = shutil.which("node")
        self.assertIsNotNone(node)
        check = subprocess.run([node, "--check", "assets/prompt-engine.js"], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)

        pe_js = (ROOT / "assets/prompt-engine.js").read_text(encoding="utf-8")
        pb_html = (ROOT / "assets/prompt-builder.html").read_text(encoding="utf-8")
        dash_html = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        for n in range(8, 13):
            self.assertIn(f'"{n}":', pe_js)
            self.assertIn(f'id="scard-snip-{n}"', pb_html)
        self.assertIn("compile_messages_to_artifact", pe_js)
        self.assertIn("workspace:", pe_js)
        self.assertIn("compileArchiveRange", dash_html)
        self.assertIn("prompt-engine.js?v=20261214-04", dash_html)


if __name__ == "__main__":
    unittest.main()
