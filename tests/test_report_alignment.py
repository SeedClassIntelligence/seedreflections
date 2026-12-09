"""Tests verifying the 4-stage planned changes alignment:
1. Truthful Agent branding & source_platform / original_model separation (Neon vs Antigravity)
2. Unified Dashboard Prompt Engine -> Run in Workspace action & evidence rules
3. Scoped append-only `add_to_seedreflections` MCP write tool + idempotency + companion isolation
4. Reviewable cross-platform idea connections with quoted passages & Confirm/Reject
"""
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

import agent_tokens
import archive_store
from scia_api.app import create_app
from scia_api.archive_bridge import extract_original_model, normalize_source_platform
from support import remove_temp

ROOT = Path(__file__).resolve().parents[1]


class PlannedChangesAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "archive.db"
        self.p1 = patch.object(archive_store, "DB_PATH", self.db_path)
        self.p2 = patch.object(agent_tokens, "DB_PATH", self.root / "tokens.db")
        self.p1.start()
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        remove_temp(self.temp)

    def test_stage1_provenance_separation_and_truthful_agent_branding(self):
        # Antigravity is a source platform, never a model; Neon is a model, never a source platform
        self.assertEqual(normalize_source_platform("antigravity"), "Antigravity")
        self.assertEqual(normalize_source_platform("claude_code"), "Claude Code")
        self.assertEqual(normalize_source_platform("google/gemini-4-neon"), "Archive")
        self.assertIsNone(extract_original_model({"platform": "antigravity", "title": "Session"}))
        self.assertEqual(
            extract_original_model({"platform": "antigravity", "original_model": "google/gemini-4-neon"}),
            "google/gemini-4-neon",
        )

        # AgentWorkspace.tsx must not claim OpenCode / Goose execute authorized folder sandboxes
        ws_tsx = (ROOT / "web" / "src" / "embed" / "AgentWorkspace.tsx").read_text(encoding="utf-8")
        self.assertNotIn("Allow OpenCode / Goose to work in an authorized folder", ws_tsx)
        self.assertIn("SeedReflections Workspace Agent", ws_tsx)
        self.assertIn("SeedReflections Local Folder Agent", ws_tsx)

    def test_stage2_prompt_engine_run_in_workspace_and_evidence_rules(self):
        builder_html = (ROOT / "assets" / "prompt-builder.html").read_text(encoding="utf-8")
        engine_js = (ROOT / "assets" / "prompt-engine.js").read_text(encoding="utf-8")
        dash_html = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        self.assertIn("btn-wiz-run-workspace", builder_html)
        self.assertIn("Run in Workspace", builder_html)
        self.assertIn("Missing or Unverified Evidence", engine_js)
        self.assertIn("[Proposed]", engine_js)
        self.assertIn("runWizardPromptInWorkspace", engine_js)
        self.assertIn("window.runPromptInWorkspace", dash_html)

    def test_stage3_mcp_add_to_seedreflections_preview_append_and_idempotency(self):
        app = create_app(mode="local", data_dir=self.root / "data")
        token_info = agent_tokens.create_token("local", "Antigravity Client")
        headers = {"Authorization": f"Bearer {token_info['token']}"}
        with TestClient(app) as client:
            # 1. tools/list advertises add_to_seedreflections on connector tokens
            listed = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            self.assertEqual(listed.status_code, 200)
            tools = {t["name"]: t for t in listed.json()["result"]["tools"]}
            self.assertIn("add_to_seedreflections", tools)
            self.assertFalse(tools["add_to_seedreflections"]["annotations"]["destructiveHint"])
            self.assertTrue(tools["add_to_seedreflections"]["annotations"]["idempotentHint"])

            args = {
                "title": "MIKH Factory Architecture Session",
                "source_platform": "Antigravity",
                "original_model": "google/gemini-4-neon",
                "messages": [
                    {"role": "user", "content": "Design the MIKH manufacturing pipeline with strict evidence rules."},
                    {"role": "assistant", "content": "Proposed 3-stage pipeline with verified provenance checks."},
                ],
            }

            # 2. dry_run previews without writing
            preview = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": {**args, "dry_run": True}}},
            )
            self.assertEqual(preview.status_code, 200)
            preview_data = json.loads(preview.json()["result"]["content"][0]["text"])
            self.assertTrue(preview_data["dry_run"])
            self.assertEqual(preview_data["message_count"], 2)

            # 3. Actual save writes thread with separated source_platform & original_model
            saved = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": args}},
            )
            self.assertEqual(saved.status_code, 200)
            saved_data = json.loads(saved.json()["result"]["content"][0]["text"])
            self.assertTrue(saved_data["saved"])
            self.assertFalse(saved_data["duplicate"])
            self.assertEqual(saved_data["source_platform"], "Antigravity")
            self.assertEqual(saved_data["original_model"], "google/gemini-4-neon")
            self.assertTrue(saved_data["conversation_id"])

            # 4. Duplicate send is idempotent
            dup = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": args}},
            )
            dup_data = json.loads(dup.json()["result"]["content"][0]["text"])
            self.assertFalse(dup_data["saved"])
            self.assertTrue(dup_data["duplicate"])
            self.assertEqual(dup_data["conversation_id"], saved_data["conversation_id"])

            # 5. Immediately searchable via search_archive
            searched = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "search_archive", "arguments": {"query": "MIKH manufacturing"}}},
            )
            self.assertIn("MIKH Factory Architecture Session", searched.json()["result"]["content"][0]["text"])

    def test_stage4_cross_platform_candidate_links_include_platforms_and_quoted_excerpts(self):
        archive_store.initialize()
        archive_store.import_text(
            "We decided to build the MIKH manufacturing provenance ledger with cryptographic attestation and hardware telemetry checkpoints.",
            title="MIKH Ledger Concept",
        )
        archive_store.import_text(
            "Next action: implement the MIKH manufacturing provenance ledger and cryptographic attestation telemetry checkpoints in Rust.",
            title="MIKH Ledger Implementation",
        )
        convs = {c["title"]: c["id"] for c in archive_store.list_conversations(limit=10)}
        cid1, cid2 = convs["MIKH Ledger Concept"], convs["MIKH Ledger Implementation"]
        with archive_store._connect() as db:
            db.execute("UPDATE conversations SET platform='chatgpt' WHERE id=?", (cid1,))
            db.execute("UPDATE conversations SET platform='antigravity' WHERE id=?", (cid2,))
        archive_store.analyze_conversation(cid1)
        archive_store.analyze_conversation(cid2)
        archive_store.generate_candidate_links(min_score=0.10, min_shared=2)

        links = archive_store.list_candidate_links(status="pending")
        self.assertGreaterEqual(len(links), 1)
        top = links[0]
        self.assertTrue(top["cross_platform"])
        self.assertEqual({top["left_platform"], top["right_platform"]}, {"chatgpt", "antigravity"})
        self.assertTrue(top["left_excerpt"])
        self.assertTrue(top["right_excerpt"])
        self.assertEqual(top["evidence_origin"], "rule_based")

        # Confirming moves link out of pending
        reviewed = archive_store.review_candidate_link(top["id"], "accept")
        self.assertEqual(reviewed["status"], "accepted")
        self.assertEqual(len(archive_store.list_candidate_links(status="pending")), len(links) - 1)


if __name__ == "__main__":
    unittest.main()
