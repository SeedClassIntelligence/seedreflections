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
        import secret_store
        secrets = patch.object(secret_store, "DB_PATH", db_file)
        secrets.start()
        self.addCleanup(secrets.stop)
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
        for idx in range(1, 90):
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
        self.assertEqual(cov["messages_total"], 90)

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
        seed_lines = [
            "We decided to enforce strict verbatim source verification.",
            "We should isolate batch undo history inside SQLite.",
            "I want server-side platform filters across all sources.",
            "We need paginated rendering for long conversation threads.",
        ]
        mapping_120 = {
            f"m-{i}": {
                "id": f"m-{i}",
                "message": {
                    "author": {"role": "user" if (i <= len(seed_lines) or i % 2 == 0) else "assistant"},
                    "content": {
                        "parts": [
                            seed_lines[i - 1]
                            if i <= len(seed_lines)
                            else f"Message {i}: Routine log turn {i} verifying message pagination order."
                        ]
                    },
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

        # Manually reject 1 older finding and defer 1 finding BEFORE running bulk dismiss.
        all_before = client.get("/api/v2/candidates?status=pending&limit=200").json()["candidates"]
        self.assertGreaterEqual(len(all_before), 3)
        older_rejected_id = all_before[0]["id"]
        prior_deferred_id = all_before[1]["id"]
        archive_store.review_candidate(older_rejected_id, "reject")
        archive_store.review_candidate(prior_deferred_id, "defer")

        prev = client.get("/api/v2/candidates/bulk-preview?scope=rule_based").json()
        self.assertTrue(prev["ok"])
        expected_count = prev["count"]
        self.assertEqual(expected_count, len(all_before) - 1)  # pending + deferred (excludes older rejected)
        self.assertTrue(len(prev["sample_items"]) > 0)

        cleared = client.post("/api/v2/candidates/bulk-review", json={"action": "reject", "scope": "rule_based"}).json()
        self.assertEqual(cleared["updated"], expected_count)
        batch_id = cleared.get("batch_id")
        self.assertTrue(batch_id)
        self.assertEqual(client.get("/api/v2/candidates?status=pending").json()["total"], 0)

        # Blanket reopen WITHOUT batch_id MUST be refused (400) so older decisions cannot be reversed!
        bad_reopen = client.post("/api/v2/candidates/bulk-review", json={"action": "reopen", "scope": "rule_based"})
        self.assertEqual(bad_reopen.status_code, 400)

        # Batch-scoped Undo restores ONLY the batch's exact affected items back to their exact prior states.
        undone = client.post("/api/v2/candidates/bulk-review/undo", json={"batch_id": batch_id}).json()
        self.assertEqual(undone["restored"], expected_count)
        # Older rejected finding stays rejected!
        self.assertEqual(archive_store.get_candidate_detail(older_rejected_id)["candidate"]["status"], "rejected")
        # Previously deferred finding returns to deferred (not blindly pending)!
        self.assertEqual(archive_store.get_candidate_detail(prior_deferred_id)["candidate"]["status"], "deferred")
        # Pending findings return to pending!
        self.assertEqual(client.get("/api/v2/candidates?status=pending").json()["total"], len(all_before) - 2)
        # Repeating Undo on the same batch_id is idempotent (restores 0)
        again = client.post("/api/v2/candidates/bulk-review/undo", json={"batch_id": batch_id}).json()
        self.assertTrue(again.get("already_undone"))
        self.assertEqual(again["restored"], 0)

    def test_tenant_bulk_dismiss_undo_preserves_older_decisions_and_isolates_workspaces(self):
        ws_a, ws_b = "ws-undo-a", "ws-undo-b"
        payload = json.dumps(
            [
                {
                    "id": "t-undo-1",
                    "title": "Tenant Undo Test",
                    "messages": [
                        {"role": "user", "content": "We decided to split storage layers cleanly across workspaces."},
                        {"role": "user", "content": "We should isolate undo batches strictly per tenant workspace."},
                        {"role": "user", "content": "I want exact prior statuses preserved when undoing a batch."},
                        {"role": "user", "content": "We need verified audit logs for every dismissed review queue."},
                    ],
                }
            ]
        ).encode("utf-8")
        tenant_archive_store.import_json(ws_a, payload, filename="chatgpt.json")
        cid = tenant_archive_store.list_conversations(ws_a, limit=5)[0]["id"]
        tenant_archive_store.analyze(ws_a, cid)
        cands = tenant_archive_store.list_candidates(ws_a, status="pending", limit=50)
        self.assertGreaterEqual(len(cands), 3)

        old_rej = cands[0]["id"]
        old_def = cands[1]["id"]
        tenant_archive_store.review(ws_a, old_rej, "reject")
        tenant_archive_store.review(ws_a, old_def, "defer")

        cleared = tenant_archive_store.bulk_review(ws_a, "reject", scope="rule_based")
        batch_id = cleared["batch_id"]
        self.assertTrue(batch_id)
        self.assertEqual(cleared["updated"], len(cands) - 1)

        # Workspace B cannot undo Workspace A's batch
        with self.assertRaises(KeyError):
            tenant_archive_store.undo_bulk_review(ws_b, batch_id)

        # Blanket reopen without batch_id rejected
        with self.assertRaises(ValueError):
            tenant_archive_store.bulk_review(ws_a, "reopen", scope="rule_based")

        # Undo in Workspace A restores exact prior states and never touches old_rej
        undone = tenant_archive_store.undo_bulk_review(ws_a, batch_id)
        self.assertEqual(undone["restored"], len(cands) - 1)
        self.assertEqual(tenant_archive_store.get_candidate_detail(ws_a, old_rej)["candidate"]["status"], "rejected")
        self.assertEqual(tenant_archive_store.get_candidate_detail(ws_a, old_def)["candidate"]["status"], "deferred")

    def test_self_hosted_mode_never_falls_back_to_platform_paid_ai(self):
        self._seed_sample_local_conversation()
        orig_ws_db = workspace_store.DB_PATH
        orig_sec_db = secret_store.DB_PATH
        workspace_store.DB_PATH = self.tmp / "workspaces.db"
        secret_store.DB_PATH = self.tmp / "archive.db"
        try:
            app = create_app(data_dir=self.tmp, mode="local", legacy_data_bridge=True)
            client = TestClient(app)

            def _save_settings(provider: str = "", model: str = ""):
                ws = workspace_store.load_workspace(workspace_id="local")
                ws.setdefault("settings", {})
                ws["settings"]["api_mode"] = "self_hosted"
                ws["settings"]["llm_provider"] = provider
                ws["settings"]["llm_model"] = model
                workspace_store.save_workspace(ws, workspace_id="local")

            # Platform OpenRouter key IS set in env, Ollama is NOT available, and NO personal workspace key is saved.
            no_ollama_catalog = {
                "platform_ai": {"providers": [{"provider": "openrouter", "available": True, "models": ["z-ai/glm-5.3-flash"]}]},
                "own_key": {"providers": [{"provider": "openai", "connected": False, "models": ["gpt-4o-mini"]}]},
            }
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-platform-paid-1234567890"}), \
                 patch.object(app.state.runtime.gateway, "catalog_status", return_value=no_ollama_catalog), \
                 patch.object(app.state.runtime.gateway, "resolve_workspace_key", return_value=""):
                # Case 1: Saved self_hosted with NO provider and NO personal key -> MUST refuse (400), never bill platform!
                _save_settings("", "")
                r1 = client.get("/api/v2/analysis/ai-map/plan?limit=5")
                self.assertEqual(r1.status_code, 400, r1.text)
                self.assertIn("personal API key", r1.json()["detail"])

                # Case 2a: Saved self_hosted with unavailable provider (ollama offline) -> MUST refuse (400)
                _save_settings("ollama", "qwen2.5:7b")
                r2a = client.get("/api/v2/analysis/ai-map/plan?limit=5")
                self.assertEqual(r2a.status_code, 400, r2a.text)
                self.assertIn("Ollama", r2a.json()["detail"])

                # Case 2b: Saved self_hosted with saved cloud provider (anthropic) and no key -> MUST refuse (400)
                _save_settings("anthropic", "claude-sonnet-4-5")
                r2b = client.get("/api/v2/analysis/ai-map/plan?limit=5")
                self.assertEqual(r2b.status_code, 400, r2b.text)
                self.assertIn("personal API key", r2b.json()["detail"])

                # Case 3: Explicitly requested provider (openrouter or openai) while in self_hosted mode -> MUST refuse (400), even if billed=platform passed!
                _save_settings("", "")
                r3a = client.get("/api/v2/analysis/ai-map/plan?provider=openrouter")
                self.assertEqual(r3a.status_code, 400, r3a.text)
                self.assertIn("personal API key", r3a.json()["detail"])
                r3b = client.get("/api/v2/analysis/ai-map/plan?provider=openrouter&billed=platform")
                self.assertEqual(r3b.status_code, 400, r3b.text)
                r3c = client.get("/api/v2/analysis/ai-map/plan?provider=ollama")
                self.assertEqual(r3c.status_code, 400, r3c.text)

            # Case 4: If reading saved AI settings fails, MUST fail closed (400) — never silently pick Managed/platform AI!
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-platform-paid-1234567890"}), \
                 patch.object(app.state.runtime.gateway, "catalog_status", return_value=no_ollama_catalog), \
                 patch.object(workspace_store, "load_workspace", side_effect=RuntimeError("simulated settings db failure")):
                r4 = client.get("/api/v2/analysis/ai-map/plan?limit=5")
                self.assertEqual(r4.status_code, 400, r4.text)
                self.assertIn("saved AI settings", r4.json()["detail"])
        finally:
            workspace_store.DB_PATH = orig_ws_db
            secret_store.DB_PATH = orig_sec_db

    def test_large_takeout_zip_json_streams_and_rejects_truncated_or_corrupt_members(self):
        # 1. Verify _iter_json_stream decodes complete top-level arrays and wrapped {"conversations": [...]} objects cleanly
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
                ],
                "exported_at": "2026-12-09T00:00:00Z",
            }
        )
        arr_items = list(source_formats._iter_json_stream(io.StringIO(arr_payload), "exports", "arr.json", chunk_size=32))
        wrap_items = list(source_formats._iter_json_stream(io.StringIO(wrapped_payload), "exports", "wrap.json", chunk_size=24))
        self.assertEqual([i["title"] for i in arr_items], ["Top Array Chat", "Second Array Chat"])
        self.assertEqual([i["title"] for i in wrap_items], ["Wrapped Stream Chat"])

        # 2. Verify truncated top-level array AND truncated wrapped export MUST raise ValueError (never silently return partial items!)
        truncated_array = '[{"id":"s1","title":"Before Cut","messages":[{"role":"user","content":"Valid prefix"}]}, {"id":"s2","title":"Cut'
        with self.assertRaises(ValueError):
            list(source_formats._iter_json_stream(io.StringIO(truncated_array), "exports", "trunc_arr.json", chunk_size=24))

        truncated_wrapped_mid = '{"conversations":[{"id":"w1","title":"Before Cut","messages":[{"role":"user","content":"Valid prefix"}]}, {"id":'
        with self.assertRaises(ValueError):
            list(source_formats._iter_json_stream(io.StringIO(truncated_wrapped_mid), "exports", "trunc_wrap1.json", chunk_size=24))

        truncated_wrapped_tail = '{"conversations":[{"id":"w1","title":"Before Cut","messages":[{"role":"user","content":"Valid prefix"}]}]'
        with self.assertRaises(ValueError):
            list(source_formats._iter_json_stream(io.StringIO(truncated_wrapped_tail), "exports", "trunc_wrap2.json", chunk_size=24))

        # 3. Verify corrupt JSON inside an exports .zip raises IncompleteSourceError naming the exact failed member (so SeedBridge never marks it synced)
        source_formats.LAST_ZIP_WARNINGS.clear()
        zpath = self.tmp / "takeout-corrupt.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("Takeout/Gemini Apps/conversations.json", "{corrupt-not-valid-json")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with self.assertRaises(source_formats.IncompleteSourceError) as ctx:
                list(source_formats.iter_conversations_from_file(zpath, self.tmp, "exports"))
        self.assertIn("conversations.json", str(ctx.exception))
        self.assertTrue(any("conversations.json" in m["member"] for m in ctx.exception.members))
        self.assertGreaterEqual(len(source_formats.LAST_ZIP_WARNINGS), 1)
        self.assertTrue(any(issubclass(w.category, RuntimeWarning) for w in caught))

        # 4. Verify connector_store.sync_connector refuses to mark a damaged ZIP as synced and reports failed_members
        import connector_store
        orig_conn_db = connector_store.DB_PATH
        connector_store.DB_PATH = self.tmp / "archive.db"
        try:
            export_dir = self.tmp / "exports_dir"
            export_dir.mkdir(exist_ok=True)
            damaged_zip = export_dir / "takeout-damaged.zip"
            with zipfile.ZipFile(damaged_zip, "w") as zf:
                zf.writestr("Takeout/Gemini Apps/conversations.json", '[{"id":"a","title":"Cut","messages":[{"role":"user","content":"hi"}]}, {"id":')
            conn = connector_store.add_connector("exports", str(export_dir))
            report = connector_store.sync_connector(conn["id"])
            self.assertEqual(report["status"], "attention")
            self.assertEqual(report["files_changed"], 0)
            self.assertEqual(len(report["errors"]), 1)
            self.assertIn("conversations.json", report["errors"][0]["error"])
            self.assertTrue(any("conversations.json" in m["member"] for m in report["errors"][0].get("failed_members", [])))
            self.assertEqual(connector_store.connector_health(conn["id"])["tracked_files"], 0)
        finally:
            connector_store.DB_PATH = orig_conn_db


if __name__ == "__main__":
    unittest.main()
