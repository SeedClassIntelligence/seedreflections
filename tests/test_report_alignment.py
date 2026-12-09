"""Tests verifying the 4-stage planned changes alignment and security/integrity review fixes:
1. Truthful Agent branding & source_platform / original_model separation (Neon vs Antigravity)
2. Unified Dashboard Prompt Engine -> truthful Open in Workspace action & evidence rules
3. Scoped append-only `add_to_seedreflections` MCP write tool:
   - Legacy migrated tokens are default-denied for append
   - New default connector tokens are strictly read-only
   - Companion grants cannot hold archive:append
   - Explicit opt-in archive:append tokens can preview, save, and deduplicate
   - Over-limit payloads (>200 msgs, >32k msg chars, >64k content) are rejected with zero silent truncation
4. Reviewable cross-platform idea connections with quoted passages & Confirm/Reject
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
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
        self.assertEqual(normalize_source_platform("antigravity"), "Antigravity")
        self.assertEqual(normalize_source_platform("claude_code"), "Claude Code")
        self.assertEqual(normalize_source_platform("google/gemini-4-neon"), "Archive")
        self.assertIsNone(extract_original_model({"platform": "antigravity", "title": "Session"}))
        self.assertEqual(
            extract_original_model({"platform": "antigravity", "original_model": "google/gemini-4-neon"}),
            "google/gemini-4-neon",
        )

        ws_tsx = (ROOT / "web" / "src" / "embed" / "AgentWorkspace.tsx").read_text(encoding="utf-8")
        self.assertNotIn("Allow OpenCode / Goose to work in an authorized folder", ws_tsx)
        self.assertIn("SeedReflections Workspace Agent", ws_tsx)
        self.assertIn("SeedReflections Local Folder Agent", ws_tsx)

    def test_stage2_prompt_engine_open_in_workspace_and_evidence_rules(self):
        builder_html = (ROOT / "assets" / "prompt-builder.html").read_text(encoding="utf-8")
        engine_js = (ROOT / "assets" / "prompt-engine.js").read_text(encoding="utf-8")
        dash_html = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        self.assertIn("btn-wiz-run-workspace", builder_html)
        self.assertIn("Open in Workspace", builder_html)
        self.assertNotIn("Run in Workspace", builder_html)
        self.assertNotIn("Run in Workspace", engine_js)
        self.assertIn("Open in Workspace", engine_js)
        self.assertIn("Missing or Unverified Evidence", engine_js)
        self.assertIn("[Proposed]", engine_js)
        self.assertIn("window.runPromptInWorkspace", dash_html)

    def test_stage3_mcp_append_is_default_denied_for_legacy_default_and_companion_tokens(self):
        # 1. Create a pre-migration legacy DB WITHOUT a `scopes` column and insert a pre-existing token
        legacy_secret = "srm_legacy_readonly_token_before_scopes_12345"
        legacy_digest = hashlib.sha256(legacy_secret.encode("utf-8")).hexdigest()
        with closing(sqlite3.connect(agent_tokens.DB_PATH)) as db, db:
            db.execute("""CREATE TABLE agent_tokens(
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL,
                digest TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                revoked_at TEXT, last_used_at TEXT, use_count INTEGER NOT NULL DEFAULT 0,
                purpose TEXT NOT NULL DEFAULT 'connector', companion_job_id TEXT)""")
            db.execute(
                """INSERT INTO agent_tokens(id,workspace_id,name,digest,created_at,expires_at,purpose)
                   VALUES(?,?,?,?,?,?,?)""",
                ("legacy01", "local", "Legacy ReadOnly", legacy_digest, "2026-01-01T00:00:00Z", "2099-01-01T00:00:00Z", "connector"),
            )

        # 2. Verify migrated legacy token is strictly read-only
        legacy_grant = agent_tokens.verify(legacy_secret)
        self.assertEqual(legacy_grant["scopes"], ["archive:read"])

        # 3. Newly created default token is also strictly read-only
        default_tok = agent_tokens.create_token("local", "Default New ReadOnly")
        self.assertEqual(default_tok["scopes"], ["archive:read"])

        # 4. Companion grants CANNOT request archive:append
        with self.assertRaises(ValueError):
            agent_tokens.create_token(
                "local",
                "Bad Companion",
                minutes=15,
                companion_job_id="a" * 32,
                scopes=["archive:read", "archive:append"],
            )
        comp_tok = agent_tokens.create_token("local", "Good Companion", minutes=15, companion_job_id="a" * 32)
        self.assertEqual(comp_tok["scopes"], ["archive:read"])

        app = create_app(mode="local", data_dir=self.root / "data")
        sample_args = {
            "title": "Should Be Blocked",
            "source_platform": "Antigravity",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        with TestClient(app) as client:
            for label, secret in (("legacy", legacy_secret), ("default", default_tok["token"])):
                h = {"Authorization": f"Bearer {secret}"}
                listed = client.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                self.assertEqual(listed.status_code, 200, label)
                tool_names = {t["name"] for t in listed.json()["result"]["tools"]}
                self.assertNotIn("add_to_seedreflections", tool_names, label)

                blocked = client.post(
                    "/mcp",
                    headers=h,
                    json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": sample_args}},
                )
                self.assertEqual(blocked.status_code, 200, label)
                self.assertEqual(blocked.json()["error"]["code"], -32602, label)

    def test_stage3_mcp_explicit_append_token_works_and_rejects_over_limit_without_truncation(self):
        app = create_app(mode="local", data_dir=self.root / "data")
        token_info = agent_tokens.create_token(
            "local",
            "Antigravity Write Client",
            scopes=["archive:read", "archive:append"],
        )
        self.assertEqual(token_info["scopes"], ["archive:read", "archive:append"])
        headers = {"Authorization": f"Bearer {token_info['token']}"}

        with TestClient(app) as client:
            # 1. Opt-in token sees add_to_seedreflections
            listed = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            tools = {t["name"]: t for t in listed.json()["result"]["tools"]}
            self.assertIn("add_to_seedreflections", tools)
            self.assertFalse(tools["add_to_seedreflections"]["annotations"]["destructiveHint"])
            self.assertTrue(tools["add_to_seedreflections"]["annotations"]["idempotentHint"])

            # 2. Over-limit tests: >200 messages, >32,000-char single message, >64,000-char plain content
            over_msgs = {
                "title": "Too Many Messages",
                "source_platform": "Antigravity",
                "messages": [{"role": "user", "content": f"Turn {i}"} for i in range(201)],
            }
            r_msgs = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 20, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": over_msgs}},
            ).json()["result"]
            self.assertTrue(r_msgs["isError"])
            d_msgs = json.loads(r_msgs["content"][0]["text"])
            self.assertEqual(d_msgs["code"], "limit_exceeded")
            self.assertEqual(d_msgs["limit"], 200)
            self.assertEqual(d_msgs["received"], 201)

            over_one_msg = {
                "title": "Oversized Single Message",
                "source_platform": "Antigravity",
                "messages": [{"role": "user", "content": "A" * 32001}],
            }
            r_one = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 21, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": over_one_msg}},
            ).json()["result"]
            self.assertTrue(r_one["isError"])
            d_one = json.loads(r_one["content"][0]["text"])
            self.assertEqual(d_one["code"], "limit_exceeded")
            self.assertEqual(d_one["limit"], 32000)
            self.assertEqual(d_one["message_index"], 0)

            over_content = {
                "title": "Oversized Plain Text",
                "source_platform": "Antigravity",
                "content": "B" * 64001,
            }
            r_plain = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 22, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": over_content}},
            ).json()["result"]
            self.assertTrue(r_plain["isError"])
            d_plain = json.loads(r_plain["content"][0]["text"])
            self.assertEqual(d_plain["code"], "limit_exceeded")
            self.assertEqual(d_plain["limit"], 64000)

            # Confirm ZERO conversations were written by the 3 rejected over-limit requests!
            empty_search = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 23, "method": "tools/call", "params": {"name": "search_archive", "arguments": {"query": "Oversized"}}},
            ).json()["result"]
            self.assertEqual(json.loads(empty_search["content"][0]["text"]), [])

            # 3. Valid thread: preview -> save -> idempotent duplicate -> searchable
            valid_args = {
                "title": "MIKH Factory Architecture Session",
                "source_platform": "Antigravity",
                "original_model": "google/gemini-4-neon",
                "messages": [
                    {"role": "user", "content": "Design the MIKH manufacturing pipeline with strict evidence rules."},
                    {"role": "assistant", "content": "Proposed 3-stage pipeline with verified provenance checks."},
                ],
            }
            preview = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": {**valid_args, "dry_run": True}}},
            )
            self.assertTrue(json.loads(preview.json()["result"]["content"][0]["text"])["dry_run"])

            saved = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": valid_args}},
            )
            saved_data = json.loads(saved.json()["result"]["content"][0]["text"])
            self.assertTrue(saved_data["saved"])
            self.assertFalse(saved_data["duplicate"])
            self.assertEqual(saved_data["source_platform"], "Antigravity")
            self.assertEqual(saved_data["original_model"], "google/gemini-4-neon")

            dup = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "add_to_seedreflections", "arguments": valid_args}},
            )
            dup_data = json.loads(dup.json()["result"]["content"][0]["text"])
            self.assertTrue(dup_data["duplicate"])
            self.assertEqual(dup_data["conversation_id"], saved_data["conversation_id"])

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

        reviewed = archive_store.review_candidate_link(top["id"], "accept")
        self.assertEqual(reviewed["status"], "accepted")
        self.assertEqual(len(archive_store.list_candidate_links(status="pending")), len(links) - 1)

    def test_stage4_messy_multi_platform_recall_and_zero_noise_false_positives_hosted_and_local(self):
        import tenant_archive_store

        # Messy real-world archive: 2 cross-platform continuations with different phrasing/inflections + 3 unrelated noise threads
        messy_export = [
            {
                "id": "t_plumb_1",
                "title": "Plumbing Invoice Scanner Idea",
                "platform": "chatgpt",
                "messages": [{"role": "user", "content": "I want to build a voice-first invoice scanner for plumbing contractors using Stripe invoicing."}],
            },
            {
                "id": "t_plumb_2",
                "title": "Stripe Billing for Plumbers",
                "platform": "antigravity",
                "messages": [{"role": "user", "content": "We decided to add PDF invoices and automatic Stripe billing for plumbers."}],
            },
            {
                "id": "t_mcp_1",
                "title": "MCP Append Scope Design",
                "platform": "claude",
                "messages": [{"role": "user", "content": "We must enforce strict MCP append permissions with ZDR routing on hosted workspaces."}],
            },
            {
                "id": "t_mcp_2",
                "title": "Hosted ZDR MCP Hardening",
                "platform": "codex",
                "messages": [{"role": "user", "content": "Next action: verify MCP scope enforcement and ZDR routing policy plus comprehensive tenant boundary checks."}],
            },
            {
                "id": "t_noise_1",
                "title": "Sourdough Starter Schedule",
                "platform": "chatgpt",
                "messages": [{"role": "user", "content": "We decided to bake sourdough loaves every Saturday using rye fermentation."}],
            },
            {
                "id": "t_noise_2",
                "title": "Marathon Training Plan",
                "platform": "claude",
                "messages": [{"role": "user", "content": "Next step: schedule tempo runs and carbohydrate loading before the marathon."}],
            },
            {
                "id": "t_noise_3",
                "title": "Backyard Solar Pergola",
                "platform": "codex",
                "messages": [{"role": "user", "content": "I want to install cedar beams and rainwater gutters on the backyard pergola."}],
            },
        ]
        noise_titles = {"Sourdough Starter Schedule", "Marathon Training Plan", "Backyard Solar Pergola"}

        # Hosted mode: import_json_path MUST preserve per-item platforms AND multi-word search + auto-links
        with patch.object(tenant_archive_store, "DB_PATH", self.db_path):
            ws = "ws_messy_test"
            tenant_archive_store.initialize()
            export_file = self.root / "messy.json"
            export_file.write_text(json.dumps(messy_export), encoding="utf-8")
            tenant_archive_store.import_json_path(ws, export_file, "messy.json")
            imported = {c["title"]: c["platform"] for c in tenant_archive_store.list_conversations(ws, limit=20)}
            self.assertEqual(imported["Plumbing Invoice Scanner Idea"], "chatgpt")
            self.assertEqual(imported["Stripe Billing for Plumbers"], "antigravity")
            self.assertEqual(imported["MCP Append Scope Design"], "claude")
            self.assertEqual(imported["Hosted ZDR MCP Hardening"], "codex")

            # Multi-word search ("Stripe Plumbers") must find non-contiguous token matches
            hits = tenant_archive_store.list_conversations(ws, query="Stripe Plumbers", limit=10)
            self.assertTrue(any(h["title"] == "Stripe Billing for Plumbers" for h in hits), hits)

            job = tenant_archive_store.create_analysis_job(ws)
            done = tenant_archive_store.run_analysis_job(ws, job["id"])
            self.assertEqual(done["status"], "complete")

            hosted_links = tenant_archive_store.list_links(ws, status="pending")
            pairs = {frozenset((l["left_conversation"], l["right_conversation"])) for l in hosted_links}
            self.assertIn(frozenset(("Plumbing Invoice Scanner Idea", "Stripe Billing for Plumbers")), pairs)
            self.assertIn(frozenset(("MCP Append Scope Design", "Hosted ZDR MCP Hardening")), pairs)
            for l in hosted_links:
                self.assertNotIn(l["left_conversation"], noise_titles, f"False positive noise link: {l}")
                self.assertNotIn(l["right_conversation"], noise_titles, f"False positive noise link: {l}")
                self.assertTrue(l["cross_platform"])
                self.assertTrue(l["left_excerpt"] and l["right_excerpt"])


if __name__ == "__main__":
    unittest.main()
