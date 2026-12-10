"""Tests for AI Architectural Mapping, Review UI layout fixes, and Discuss-with-AI handoff."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import archive_store
import secret_store
import tenant_archive_store
import workspace_store
from cli.cli_anything.seedreflections.core import source_formats
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent

ROOT = Path(__file__).resolve().parents[1]


class AiArchitecturalMapAndReviewUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sr_aimap_"))
        self._orig_archive_db = archive_store.DB_PATH
        self._orig_tenant_db = tenant_archive_store.DB_PATH
        db_file = self.tmp / "archive.db"
        archive_store.DB_PATH = db_file
        tenant_archive_store.DB_PATH = db_file
        archive_store.initialize()
        tenant_archive_store.initialize()

    def tearDown(self) -> None:
        archive_store.DB_PATH = self._orig_archive_db
        tenant_archive_store.DB_PATH = self._orig_tenant_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_sample_local_conversation(self) -> str:
        payload = json.dumps(
            [
                {
                    "id": "conv-scia-arch-1",
                    "title": "Implementation roadmap for architectural framework",
                    "mapping": {
                        "m1": {
                            "id": "m1",
                            "message": {
                                "author": {"role": "user"},
                                "content": {
                                    "parts": [
                                        "Done. Wired _llm_perceive() as eyes/ears after SION intent lock and rendering at output."
                                    ]
                                },
                            },
                        },
                        "m2": {
                            "id": "m2",
                            "message": {
                                "author": {"role": "assistant"},
                                "content": {
                                    "parts": [
                                        "Eyes/ears and mouth as the two LLM touchpoints — perception at intake, rendering at output — with structured epistemic processing in between. Even if a test mentions mentors pushing students to abandon rural identity, the real architectural bottleneck is methodology selection quality."
                                    ]
                                },
                            },
                        },
                    },
                }
            ]
        ).encode("utf-8")
        archive_store.import_json(payload, filename="claude_export.json")
        convs = archive_store.list_conversations(limit=10)
        return convs[0]["id"]

    def test_ai_architectural_map_extracts_verified_findings_and_preserves_provenance(self):
        conv_id = self._seed_sample_local_conversation()

        def fake_transport(route, messages, tools):
            fake_json = json.dumps(
                {
                    "findings": [
                        {
                            "kind": "architecture",
                            "title": "Two-touchpoint LLM boundary (perception at intake, rendering at output)",
                            "interpretation": "Keep deterministic structured epistemic processing in the middle while using the LLM only as eyes/ears at intake and voice at output.",
                            "message_ordinal": 1,
                            "quote": "Eyes/ears and mouth as the two LLM touchpoints",
                            "rationale": "Defines the core separation between stochastic LLM calls and deterministic cognitive organs.",
                            "confidence": 0.92,
                        },
                        {
                            "kind": "decision",
                            "title": "Methodology selection quality drives output quality",
                            "interpretation": "Diagnosed that mismatched methodology selection — not rendering — causes domain drift.",
                            "message_ordinal": 1,
                            "quote": "the real architectural bottleneck is methodology selection quality",
                            "rationale": "Explicit engineering diagnosis identifying the primary lever for framework accuracy.",
                            "confidence": 0.89,
                        },
                    ]
                }
            )
            yield GatewayEvent(kind="delta", text=fake_json)
            yield GatewayEvent(
                kind="done",
                prompt_tokens=420,
                completion_tokens=180,
                cost_usd=0.0004,
                model="z-ai/glm-5.3-flash",
            )

        app = create_app(data_dir=self.tmp, mode="local", legacy_data_bridge=True)
        app.state.runtime.gateway._transport_fn = fake_transport
        client = TestClient(app)

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test-key-1234567890"}):
            resp = client.post("/api/v2/analysis/ai-map", json={"conversation_id": conv_id, "limit": 1})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["conversations_analyzed"], 1)
        self.assertEqual(data["candidates_created"], 2)
        self.assertEqual(data["model"], "z-ai/glm-5.3-flash")

        # Verify candidates entered pending Review with truthful AI architectural provenance
        listed = client.get("/api/v2/candidates?status=pending").json()
        ai_items = [c for c in listed["candidates"] if str(c.get("extraction_method") or "").startswith("ai_architectural:")]
        self.assertEqual(len(ai_items), 2)
        self.assertTrue(all(c["status"] == "pending" for c in ai_items))
        self.assertTrue(any("Two-touchpoint LLM boundary" in c["title"] for c in ai_items))
        self.assertFalse(any("rural identity" in c["title"].lower() for c in ai_items))

        # Verify candidate detail returns ai_architectural method (not hardcoded evidence_rules_v1)
        detail = archive_store.get_candidate_detail(ai_items[0]["id"])
        self.assertIsNotNone(detail)
        self.assertTrue(str(detail["method"]).startswith("ai_architectural:"))

        # Running again on the same conversation must not create duplicate candidates
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test-key-1234567890"}):
            resp2 = client.post("/api/v2/analysis/ai-map", json={"conversation_id": conv_id, "limit": 1})
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()["candidates_created"], 0)

    def test_tenant_candidate_store_migrates_extraction_method_and_returns_truthful_detail(self):
        ws_id = "ws-test-tenant-ai"
        payload = json.dumps(
            [
                {
                    "id": "t-conv-1",
                    "title": "MIKH Architecture",
                    "mapping": {
                        "n1": {"id": "n1", "message": {"author": {"role": "user"}, "content": {"parts": ["Use SION boundary gate before tool invocation."]}}},
                        "n2": {"id": "n2", "message": {"author": {"role": "assistant"}, "content": {"parts": ["Agreed: require signed ExecutionContract from all four authorities."]}}},
                    },
                }
            ]
        ).encode("utf-8")
        tenant_archive_store.import_json(ws_id, payload, filename="chatgpt.json")
        convs = tenant_archive_store.list_conversations(ws_id, limit=5)
        cid = convs[0]["id"]
        detail = tenant_archive_store.get_conversation(ws_id, cid)
        msg_id = detail["messages"][1]["id"]

        stored = tenant_archive_store.insert_ai_candidates(
            ws_id,
            cid,
            [
                {
                    "kind": "architecture",
                    "title": "Four-authority ExecutionContract boundary gate",
                    "interpretation": "External tool calls must pass a four-authority alignment gate.",
                    "message_id": msg_id,
                    "quote": "require signed ExecutionContract from all four authorities",
                    "rationale": "AI architectural analysis (qwen/qwen4-35b-a3b): Core security boundary.",
                    "confidence": 0.91,
                }
            ],
            "qwen/qwen4-35b-a3b",
        )
        self.assertEqual(stored["created"], 1)
        cands = tenant_archive_store.list_candidates(ws_id, status="pending")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["extraction_method"], "ai_architectural:qwen/qwen4-35b-a3b")
        cd = tenant_archive_store.get_candidate_detail(ws_id, cands[0]["id"])
        self.assertEqual(cd["method"], "ai_architectural:qwen/qwen4-35b-a3b")
        self.assertEqual(cd["candidate"]["source_quote"], "require signed ExecutionContract from all four authorities")
        # Already AI-mapped conversation should not be re-selected by batch queue
        self.assertEqual(tenant_archive_store.list_conversations_needing_ai_map(ws_id, limit=5), [])

    def test_review_ui_removes_nested_scrollbars_fixes_navbar_and_adds_discuss_and_ai_map(self):
        dash = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        # Nested scrollbars removed from .ctx-msg
        self.assertNotIn("max-height:200px;overflow:auto", dash)
        self.assertNotIn("max-height:340px", dash)
        # Solid opaque navbar (no semi-transparent rgba bleed-through)
        self.assertNotIn("background: rgba(251, 252, 253, 0.90)", dash)
        # Discuss with AI + AI Deep Map wired cleanly
        self.assertIn("function inboxDiscussWithAI()", dash)
        self.assertIn("function discussCandidateLinkWithAI(", dash)
        self.assertIn("async function runAiDeepMap(", dash)
        self.assertIn("id=\"ai-deep-map-btn\"", dash)
        self.assertIn("id=\"review-ai-deep-map-btn\"", dash)
        self.assertIn("id=\"inbox-discuss-ai\"", dash)
        # Dark-mode regression guards: no hardcoded white card backgrounds on passage boxes
        self.assertNotIn("var(--surface2,#f8fafc)", dash)
        dark_block = dash.split(':root[data-theme="dark"] {', 1)[1].split("}", 1)[0]
        self.assertIn("--surface2:", dark_block)
        # Bulk cleanup & AI-assisted review helpers present
        self.assertIn("async function bulkClearPhraseNoise()", dash)
        self.assertIn("async function bulkClearRelationships()", dash)
        self.assertIn("function reviewQueueWithAI()", dash)
        self.assertIn("function reviewRelationshipsWithAI()", dash)

        # Verify all inline <script> blocks parse with zero JS syntax errors
        node = shutil.which("node")
        if node:
            scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", dash, flags=re.DOTALL | re.IGNORECASE)
            for idx, body in enumerate(scripts):
                if not body.strip():
                    continue
                tmp_js = self.tmp / f"dash_script_{idx}.js"
                tmp_js.write_text(body, encoding="utf-8")
                chk = subprocess.run([node, "--check", str(tmp_js)], capture_output=True, text=True, timeout=15)
                self.assertEqual(chk.returncode, 0, f"Script #{idx} syntax error: {chk.stderr}")

    def test_bulk_review_and_method_filters_clear_noise_without_touching_ai_findings(self):
        # Seed two conversations with rule-based phrase matches + AI architectural findings + lexical links
        payload = json.dumps(
            [
                {
                    "id": "conv-noise-1",
                    "title": "Decision framework chat",
                    "mapping": {
                        "m1": {"id": "m1", "message": {"author": {"role": "user"}, "content": {"parts": ["We decided to separate lexical scanning from AI architectural mapping."]}}},
                        "m2": {"id": "m2", "message": {"author": {"role": "assistant"}, "content": {"parts": ["I suggest we keep a deterministic two-pass boundary for safety and cost control."]}}},
                    },
                },
                {
                    "id": "conv-noise-2",
                    "title": "Boundary control chat",
                    "mapping": {
                        "m3": {"id": "m3", "message": {"author": {"role": "user"}, "content": {"parts": ["We decided to enforce deterministic boundary safety for prepaid budgets."]}}},
                        "m4": {"id": "m4", "message": {"author": {"role": "assistant"}, "content": {"parts": ["I suggest we keep deterministic boundary safety active for every batch run."]}}},
                    },
                },
            ]
        ).encode("utf-8")
        archive_store.import_json(payload, filename="chatgpt.json")
        convs = archive_store.list_conversations(limit=10)
        c1, c2 = convs[0]["id"], convs[1]["id"]
        archive_store.analyze_conversation(c1)
        archive_store.analyze_conversation(c2)

        d1 = archive_store.get_conversation(c1)
        archive_store.insert_ai_candidates(
            c1,
            [
                {
                    "kind": "architecture",
                    "title": "Two-pass lexical vs AI architectural separation",
                    "interpretation": "Keep deterministic boundary scans distinct from spend-governed AI architectural analysis.",
                    "message_id": d1["messages"][0]["id"],
                    "quote": "separate lexical scanning from AI architectural mapping",
                    "rationale": "AI architectural analysis (glm-5.3-flash): Core pipeline separation.",
                    "confidence": 0.93,
                }
            ],
            "glm-5.3-flash",
        )
        archive_store.generate_candidate_links(min_score=0.05, min_shared=1)

        app = create_app(data_dir=self.tmp, mode="local", legacy_data_bridge=True)
        client = TestClient(app)

        # Method filters return exact slices
        ai_only = client.get("/api/v2/candidates?status=pending&method=ai").json()
        rule_only = client.get("/api/v2/candidates?status=pending&method=rule").json()
        self.assertEqual(ai_only["total"], 1)
        self.assertGreaterEqual(rule_only["total"], 2)

        # Bulk-accept must ALWAYS be rejected (400)
        bad_bulk = client.post("/api/v2/candidates/bulk-review", json={"action": "accept", "scope": "rule_based"})
        self.assertEqual(bad_bulk.status_code, 400)

        # Clear rule-based phrase-scan noise in one click -> AI architectural finding survives!
        cleared = client.post("/api/v2/candidates/bulk-review", json={"action": "reject", "scope": "rule_based"})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertGreaterEqual(cleared.json()["updated"], 2)

        remaining_pending = client.get("/api/v2/candidates?status=pending").json()
        self.assertEqual(remaining_pending["total"], 1)
        self.assertTrue(remaining_pending["candidates"][0]["extraction_method"].startswith("ai_architectural:"))

        # Clear all pending lexical relationships in one click
        cleared_links = client.post("/api/v2/relationships/bulk-review", json={"action": "reject", "scope": "all_pending"})
        self.assertEqual(cleared_links.status_code, 200, cleared_links.text)
        self.assertEqual(archive_store.count_candidate_links("pending"), 0)

    def test_fabricated_quote_is_rejected_even_with_valid_message_ordinal(self):
        conv_id = self._seed_sample_local_conversation()

        def fake_transport(route, messages, tools):
            fake_json = json.dumps(
                {
                    "findings": [
                        {
                            "kind": "architecture",
                            "title": "Fabricated quote claim",
                            "interpretation": "Invented requirement not in source text.",
                            "message_ordinal": 1,
                            "quote": "Completely fabricated sentence absent from every message in the transcript",
                            "rationale": "Should be rejected by strict verifier.",
                            "confidence": 0.96,
                        },
                        {
                            "kind": "architecture",
                            "title": "Verified two-touchpoint boundary",
                            "interpretation": "LLM serves as intake eyes/ears and output renderer.",
                            "message_ordinal": 1,
                            "quote": "Eyes/ears and mouth as the two LLM touchpoints",
                            "rationale": "Directly grounded verbatim.",
                            "confidence": 0.91,
                        },
                    ]
                }
            )
            yield GatewayEvent(kind="delta", text=fake_json)
            yield GatewayEvent(kind="done", prompt_tokens=150, completion_tokens=90, cost_usd=0.0001, model="z-ai/glm-5.3-flash")

        app = create_app(data_dir=self.tmp, mode="local", legacy_data_bridge=True)
        app.state.runtime.gateway._transport_fn = fake_transport
        client = TestClient(app)

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test-key-1234567890"}):
            resp = client.post("/api/v2/analysis/ai-map", json={"conversation_id": conv_id, "limit": 1})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["candidates_created"], 1)
        self.assertGreaterEqual(data["rejected_unverified"], 1)

        listed = client.get("/api/v2/candidates?status=pending").json()
        titles = [c["title"] for c in listed["candidates"]]
        self.assertIn("Verified two-touchpoint boundary", titles)
        self.assertNotIn("Fabricated quote claim", titles)

    def test_long_thread_sampling_disclosed_in_coverage_and_rationale(self):
        verbatim = "Architecture keeps raw evidence immutable inside local SQLite frames."
        msgs = [{"id": "m-0", "role": "user", "content": verbatim}]
        filler = "Detailed technical discussion step about archive segmentation and indexing " * 14
        for idx in range(1, 34):
            msgs.append({"id": f"m-{idx}", "role": "assistant" if idx % 2 else "user", "content": f"Turn {idx}: {filler}"})
        payload = json.dumps([{"id": "conv-long-sampled", "title": "Long Sampled Thread", "messages": msgs}]).encode("utf-8")
        archive_store.import_json(payload, filename="claude_long.json")
        cid = archive_store.list_conversations(limit=5)[0]["id"]

        def fake_transport(route, messages, tools):
            fake_json = json.dumps(
                {
                    "findings": [
                        {
                            "kind": "architecture",
                            "title": "Immutable raw evidence in SQLite",
                            "interpretation": "Raw source messages stay immutable inside local SQLite frames.",
                            "message_ordinal": 1,
                            "quote": verbatim,
                            "rationale": "Explicit architectural constraint.",
                            "confidence": 0.90,
                        }
                    ]
                }
            )
            yield GatewayEvent(kind="delta", text=fake_json)
            yield GatewayEvent(kind="done", prompt_tokens=500, completion_tokens=80, cost_usd=0.0002, model="z-ai/glm-5.3-flash")

        app = create_app(data_dir=self.tmp, mode="local", legacy_data_bridge=True)
        app.state.runtime.gateway._transport_fn = fake_transport
        client = TestClient(app)

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test-key-1234567890"}):
            resp = client.post("/api/v2/analysis/ai-map", json={"conversation_id": cid, "limit": 1})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertGreaterEqual(data["sampled_conversations"], 1)
        cov = data["results"][0]["coverage"]
        self.assertTrue(cov["sampled"])
        self.assertLess(cov["messages_included"], cov["messages_total"])
        self.assertEqual(cov["messages_total"], 34)

        listed = client.get("/api/v2/candidates?status=pending").json()
        self.assertEqual(len(listed["candidates"]), 1)
        self.assertIn("[sampled", listed["candidates"][0]["rationale"])

    def test_ai_map_plan_respects_saved_own_key_over_managed(self):
        self._seed_sample_local_conversation()
        orig_ws_db = workspace_store.DB_PATH
        orig_sec_db = secret_store.DB_PATH
        workspace_store.DB_PATH = self.tmp / "workspaces.db"
        secret_store.DB_PATH = self.tmp / "archive.db"
        try:
            ws = workspace_store.load_workspace(workspace_id="local")
            ws.setdefault("settings", {})
            ws["settings"]["api_mode"] = "self_hosted"
            ws["settings"]["llm_provider"] = "openai"
            ws["settings"]["llm_model"] = "gpt-4o-mini"
            workspace_store.save_workspace(ws, workspace_id="local")

            app = create_app(data_dir=self.tmp, mode="local", legacy_data_bridge=True)
            client = TestClient(app)
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-managed-1234567890", "OPENAI_API_KEY": "sk-openai-own-987654321"}), \
                 patch.object(app.state.runtime.gateway, "resolve_workspace_key", side_effect=lambda ws_id, prov: "sk-openai-own-987654321" if prov == "openai" else ""):
                plan_resp = client.get("/api/v2/analysis/ai-map/plan?limit=5")
            self.assertEqual(plan_resp.status_code, 200, plan_resp.text)
            plan = plan_resp.json()
            self.assertEqual(plan["provider"], "openai")
            self.assertEqual(plan["model"], "gpt-4o-mini")
            self.assertEqual(plan["billed"], "own_key")
        finally:
            workspace_store.DB_PATH = orig_ws_db
            secret_store.DB_PATH = orig_sec_db

    def test_merged_overview_platform_facets_message_pagination_and_bulk_preview_undo(self):
        mapping_120 = {
            f"m-{i}": {
                "id": f"m-{i}",
                "message": {
                    "author": {"role": "user" if i % 2 == 0 else "assistant"},
                    "content": {"parts": [f"Message {i}: We should keep source-verified findings separated from noise."]},
                },
            }
            for i in range(1, 121)
        }
        archive_store.import_json(
            json.dumps([{"id": "chatgpt-120", "title": "Long ChatGPT Thread", "mapping": mapping_120}]).encode("utf-8"),
            filename="conversations.json",
        )
        archive_store.import_json(
            json.dumps(
                [
                    {
                        "id": "claude-1",
                        "title": "Claude Design Thread",
                        "chat_messages": [
                            {"uuid": "c1", "sender": "human", "text": "We decided to organize every project cleanly."}
                        ],
                    }
                ]
            ).encode("utf-8"),
            filename="claude_export.json",
        )
        convs = archive_store.list_conversations(limit=10)
        long_conv = next(c for c in convs if c["title"] == "Long ChatGPT Thread")
        archive_store.analyze_conversation(long_conv["id"])

        app = create_app(data_dir=self.tmp, mode="local", legacy_data_bridge=True)
        client = TestClient(app)

        ov = client.get("/api/v2/overview").json()
        self.assertEqual(ov["total"], 2)
        self.assertEqual(ov["analyzed"], 1)
        self.assertEqual(ov["unmapped"], 1)
        providers = {row["source_provider"] for row in ov["source_coverage"]}
        self.assertNotIn("unknown", providers)
        self.assertIn("chatgpt", providers)
        self.assertIn("claude", providers)

        filtered = client.get("/api/v2/conversations?platform=claude").json()
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["archive_total"], 2)
        self.assertEqual(filtered["conversations"][0]["title"], "Claude Design Thread")
        facet_platforms = set(filtered["source_facets"].keys())
        self.assertIn("chatgpt", facet_platforms)
        self.assertIn("claude", facet_platforms)

        msg_80_id = archive_store.get_conversation_messages_page(long_conv["id"], offset=79, limit=1)["messages"][0]["id"]
        page = client.get(
            f"/api/v2/conversations/{long_conv['id']}/messages?around_message_id={msg_80_id}&limit=20"
        ).json()
        self.assertEqual(page["total_messages"], 120)
        self.assertTrue(page["has_prev"])
        self.assertTrue(page["has_next"])
        self.assertIn(msg_80_id, [m["id"] for m in page["messages"]])

        prev = client.get("/api/v2/candidates/bulk-preview?scope=rule_based").json()
        self.assertTrue(prev["ok"])
        expected_count = prev["count"]
        self.assertGreater(expected_count, 0)
        self.assertTrue(len(prev["sample_items"]) > 0)

        cleared = client.post("/api/v2/candidates/bulk-review", json={"action": "reject", "scope": "rule_based"}).json()
        self.assertEqual(cleared["updated"], expected_count)
        self.assertEqual(client.get("/api/v2/candidates?status=pending").json()["total"], 0)

        undone = client.post("/api/v2/candidates/bulk-review", json={"action": "reopen", "scope": "rule_based"}).json()
        self.assertEqual(undone["updated"], expected_count)
        self.assertEqual(client.get("/api/v2/candidates?status=pending").json()["total"], expected_count)

    def test_large_takeout_zip_json_streams_and_warns_on_corrupt_member(self):
        # 1. Verify _iter_json_stream decodes both top-level arrays and wrapped {"conversations": [...]} objects cleanly
        arr_payload = json.dumps(
            [
                {"id": "s1", "title": "Top Array Chat", "messages": [{"role": "user", "content": "Hello streamed array"}]},
                {"id": "s2", "title": "Second Array Chat", "messages": [{"role": "assistant", "content": "Reply in stream"}]},
            ]
        )
        wrapped_payload = json.dumps(
            {
                "conversations": [
                    {"id": "w1", "title": "Wrapped Stream Chat", "messages": [{"role": "user", "content": "Wrapped streaming works"}]}
                ]
            }
        )
        arr_items = list(source_formats._iter_json_stream(io.StringIO(arr_payload), "exports", "arr.json", chunk_size=32))
        wrap_items = list(source_formats._iter_json_stream(io.StringIO(wrapped_payload), "exports", "wrap.json", chunk_size=24))
        self.assertEqual([i["title"] for i in arr_items], ["Top Array Chat", "Second Array Chat"])
        self.assertEqual([i["title"] for i in wrap_items], ["Wrapped Stream Chat"])

        # 2. Verify corrupt JSON inside an exports .zip emits RuntimeWarning and appends to LAST_ZIP_WARNINGS instead of silent swallow
        source_formats.LAST_ZIP_WARNINGS.clear()
        zpath = self.tmp / "takeout-corrupt.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("Takeout/Gemini Apps/conversations.json", "{corrupt-not-valid-json")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            out = list(source_formats.iter_conversations_from_file(zpath, self.tmp, "exports"))
        self.assertEqual(out, [])
        self.assertGreaterEqual(len(source_formats.LAST_ZIP_WARNINGS), 1)
        self.assertTrue(any("conversations.json" in w["member"] for w in source_formats.LAST_ZIP_WARNINGS))
        self.assertTrue(any(issubclass(w.category, RuntimeWarning) for w in caught))


if __name__ == "__main__":
    unittest.main()
