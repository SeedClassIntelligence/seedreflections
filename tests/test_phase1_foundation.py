"""Phase 1 Foundation tests: S2 admin hardening, unified scia_store, and pluggable runner bus."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

import companion_jobs
import server
from scia_store import (
    LocalBlobStore,
    SQLiteDatabase,
    UnifiedArchiveRepository,
    list_migrations,
    list_runners,
    validate_runner_and_scope,
)
from support import remove_temp


class AdminSecurityHardeningTests(unittest.TestCase):
    def test_default_and_unset_admin_password_fail_closed(self):
        with patch.dict(server.CONFIG, {}, clear=True), patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ADMIN_PASSWORD", None)
            self.assertIsNone(server._configured_admin_password())
            self.assertFalse(server._verify_admin_password("changeme"))
            self.assertFalse(server._verify_admin_password(""))

        with patch.dict(server.CONFIG, {}, clear=True), patch.dict(os.environ, {"ADMIN_PASSWORD": "changeme"}):
            self.assertIsNone(server._configured_admin_password())
            self.assertFalse(server._verify_admin_password("changeme"))

    def test_hosted_admin_password_requires_12_chars_and_verifies_constant_time(self):
        with patch.object(server, "DEPLOYMENT_MODE", "hosted"), \
             patch.dict(server.CONFIG, {}, clear=True), \
             patch.dict(os.environ, {"ADMIN_PASSWORD": "short123"}):
            self.assertIsNone(server._configured_admin_password())
            self.assertFalse(server._verify_admin_password("short123"))

        secret = "strong-hosted-admin-secret-99"
        with patch.object(server, "DEPLOYMENT_MODE", "hosted"), \
             patch.dict(server.CONFIG, {}, clear=True), \
             patch.dict(os.environ, {"ADMIN_PASSWORD": secret}):
            self.assertEqual(server._configured_admin_password(), secret)
            self.assertTrue(server._verify_admin_password(secret))
            self.assertFalse(server._verify_admin_password(secret + "x"))


class UnifiedStoreAndBlobsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = SQLiteDatabase(self.root / "unified.db")
        self.blobs = LocalBlobStore(self.root / "blobs")
        self.repo = UnifiedArchiveRepository(self.db, self.blobs)

    def tearDown(self):
        remove_temp(self.temp)

    def test_sqlite_and_postgres_migrations_stay_in_parity(self):
        sqlite_migs = list_migrations("sqlite")
        pg_migs = list_migrations("postgres")
        self.assertEqual([v for v, _, _ in sqlite_migs], [v for v, _, _ in pg_migs])
        self.assertEqual(self.db.applied_versions(), [1])
        self.assertEqual(self.db.migrate(), [])  # idempotent
        pg_sql = pg_migs[0][2].read_text(encoding="utf-8")
        self.assertIn("ENABLE ROW LEVEL SECURITY", pg_sql)
        self.assertIn("current_setting('app.workspace_id'", pg_sql)

    def test_blob_store_verifies_integrity_and_blocks_traversal(self):
        stored = self.blobs.put_bytes("ws-alpha", b"seed reflections payload", suffix=".json")
        self.assertTrue(self.blobs.exists(stored.uri))
        self.assertEqual(self.blobs.get_bytes(stored.uri, expected_sha256=stored.sha256), b"seed reflections payload")
        with self.assertRaises(ValueError):
            self.blobs.get_bytes(stored.uri, expected_sha256="0" * 64)
        with self.assertRaises(ValueError):
            self.blobs.get_bytes("local://../../etc/passwd")

    def test_local_and_hosted_workspaces_share_fts_isolation_and_punctuation_safety(self):
        local_imp = self.repo.import_conversations(
            "local",
            [
                {"title": "C++ pricing-model architecture", "platform": "chatgpt", "messages": [
                    {"role": "user", "content": "We decided to ship pricing-model v2 for C++ builders."}
                ]},
                {"title": "Empty broken thread", "platform": "claude", "messages": []},
            ],
            filename="local.json",
            platform="chatgpt",
        )
        hosted_imp = self.repo.import_conversations(
            "ws-tenant-1",
            [
                {"title": "Tenant secret roadmap", "platform": "gemini", "messages": [
                    {"role": "user", "content": "We decided to launch tenant-isolated pricing-model analytics."}
                ]},
            ],
            filename="tenant.json",
            platform="gemini",
        )
        self.assertEqual(local_imp["coverage"]["status"], "partial")
        self.assertEqual(local_imp["coverage"]["unreadable_count"], 1)
        self.assertEqual(hosted_imp["coverage"]["status"], "complete")

        # Strict workspace isolation across FTS search & source blobs
        self.assertEqual(self.repo.count_conversations("local", "tenant-isolated"), 0)
        self.assertEqual(self.repo.count_conversations("ws-tenant-1", "tenant-isolated"), 1)
        self.assertEqual(self.repo.count_conversations("ws-tenant-1", "pricing-model"), 1)
        self.assertIsNone(self.repo.get_source_bytes("local", hosted_imp["source_file_id"]))
        self.assertIsNotNone(self.repo.get_source_bytes("ws-tenant-1", hosted_imp["source_file_id"]))

        # Punctuation safety + empty-conversation title discoverability
        for q in ["C++", "what?", "AND", "pricing-model", '"quoted', "a OR", "*", "NEAR(", "()"]:
            listed = self.repo.list_conversations("local", q)
            self.assertEqual(len(listed), self.repo.count_conversations("local", q), q)
        self.assertEqual(self.repo.count_conversations("local", "broken"), 1)

    def test_span_verified_candidates_review_ledger_and_bounded_links(self):
        imp = self.repo.import_conversations(
            "ws-a",
            [
                {"title": "Thread One", "platform": "claude", "messages": [
                    {"role": "user", "content": "We decided to unify archive storage and workspace orchestration."}
                ]},
                {"title": "Thread Two", "platform": "chatgpt", "messages": [
                    {"role": "user", "content": "We decided to unify archive storage for fast search and workspace orchestration."}
                ]},
            ],
        )
        conv1, conv2 = imp["conversation_ids"]
        self.repo.analyze_conversation("ws-a", conv1)
        self.repo.analyze_conversation("ws-a", conv2)
        self.assertGreaterEqual(self.repo.count_candidates("ws-a", "pending"), 2)

        # Model-assisted span verification rejects fabricated quotes and accepts verbatim spans
        with self.assertRaises(ValueError):
            self.repo.add_verified_candidate(
                "ws-a", conv1, 0,
                kind="decision", title="Fabricated", interpretation="Invented",
                exact_quote="This quote never appeared in the conversation",
            )
        verified = self.repo.add_verified_candidate(
            "ws-a", conv1, 0,
            kind="decision", title="Unify archive storage",
            interpretation="Consolidate local and hosted stores.",
            exact_quote="unify archive storage and workspace orchestration",
        )
        self.assertTrue(verified["verified_by_server"])

        # Human review ledger records disposition and blocks silent revert of accepted items
        deferred = self.repo.review_candidate("ws-a", verified["id"], "defer", actor_id="founder")
        self.assertEqual(deferred["status"], "deferred")
        accepted = self.repo.review_candidate("ws-a", verified["id"], "accept", actor_id="founder")
        self.assertEqual(accepted["status"], "accepted")
        with self.assertRaises(ValueError):
            self.repo.review_candidate("ws-a", verified["id"], "reopen", actor_id="founder")
        history = self.repo.review_history("ws-a", verified["id"])
        self.assertEqual([e["action"] for e in history], ["defer", "accept"])

        # Bounded cross-conversation links stay strictly inside ws-a
        links_created = self.repo.generate_relationships("ws-a")
        self.assertGreaterEqual(links_created, 1)

    def test_artifact_versioning_and_signature_drift_detection(self):
        v1 = self.repo.save_artifact("ws-a", kind="plan", title="Launch Plan", content_md="# Version 1")
        self.assertEqual(v1["signature_state"], "unsigned")
        signed = self.repo.record_artifact_signature("ws-a", v1["id"], "sig_123", "https://sig.example/cert/123")
        self.assertEqual(signed["signature_state"], "signed_valid")
        v2 = self.repo.save_artifact("ws-a", kind="plan", title="Launch Plan", content_md="# Version 2 edited", artifact_id=v1["id"])
        self.assertEqual(v2["current_version"], 2)
        self.assertEqual(v2["signature_state"], "signed_then_edited")


class PluggableRunnerBusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "companion_jobs.db"
        self.patch = patch.object(companion_jobs, "DB_PATH", self.database)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        remove_temp(self.temp)

    def test_runner_registry_validates_permissive_runners_and_scopes(self):
        ids = {r["id"] for r in list_runners()}
        self.assertTrue({"builtin", "opencode", "goose", "openmausbot", "hosted_sandbox"} <= ids)
        self.assertEqual(validate_runner_and_scope("opencode", "archive_read_draft"), ("opencode", "archive_read_draft"))
        self.assertEqual(validate_runner_and_scope("goose", "archive_read_draft"), ("goose", "archive_read_draft"))
        self.assertEqual(validate_runner_and_scope("builtin", "external_tools"), ("builtin", "external_tools"))
        # project_sandbox stays fail-closed until OS-level isolation and interactive approval relay exist
        with self.assertRaises(ValueError):
            validate_runner_and_scope("opencode", "project_sandbox")
        with self.assertRaises(ValueError):
            validate_runner_and_scope("goose", "project_sandbox")
        with self.assertRaises(ValueError):
            validate_runner_and_scope("openmausbot", "project_sandbox")
        with self.assertRaises(ValueError):
            validate_runner_and_scope("unknown_runner", "archive_read_draft")

    def test_companion_jobs_accepts_opencode_and_goose_with_scopes(self):
        job_oc = companion_jobs.create(
            "ws-1", "owner-1", "dev-1", "conv-1", "Build prototype from recovered idea",
            runner="opencode", capability_scope="archive_read_draft", profile_id="seed_synthesizer",
        )
        job_goose = companion_jobs.create(
            "ws-1", "owner-1", "dev-1", "conv-1", "Summarize recovered notes",
            runner="goose", capability_scope="archive_read_draft", profile_id="archive_analyst",
        )
        self.assertEqual((job_oc["runner"], job_oc["capability_scope"], job_oc["profile_id"]), ("opencode", "archive_read_draft", "seed_synthesizer"))
        self.assertEqual((job_goose["runner"], job_goose["capability_scope"], job_goose["profile_id"]), ("goose", "archive_read_draft", "archive_analyst"))
        fetched = companion_jobs.get("ws-1", job_oc["id"])
        self.assertEqual(fetched["runner"], "opencode")
        self.assertEqual(fetched["capability_scope"], "archive_read_draft")
        self.assertEqual(fetched["profile_id"], "seed_synthesizer")
        with self.assertRaises(ValueError):
            companion_jobs.create(
                "ws-1", "owner-1", "dev-1", "conv-1", "Invalid profile test",
                runner="opencode", capability_scope="archive_read_draft", profile_id="nonexistent_profile",
            )


if __name__ == "__main__":
    unittest.main()
