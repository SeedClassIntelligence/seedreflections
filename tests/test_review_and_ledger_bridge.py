"""Regression tests for hosted Review Inbox candidate bridging, acceptance, and Import ledger stats."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import archive_store
import auth_store
import tenant_archive_store
import workspace_store
from scia_api.app import create_app
from support import remove_temp


class ReviewAndLedgerBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        db_file = self.root / "legacy_archive.db"
        self.patches = [
            patch.object(archive_store, "DB_PATH", db_file),
            patch.object(auth_store, "DB_PATH", db_file),
            patch.object(tenant_archive_store, "DB_PATH", db_file),
            patch.object(workspace_store, "DB_PATH", db_file),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        remove_temp(self.temp)

    def test_hosted_review_inbox_returns_and_accepts_mapped_candidates_and_ledger_has_counts(self):
        claude_payload = json.dumps(
            [
                {
                    "uuid": "claude-review-bridge-1",
                    "name": "Seed Signature Architecture Plan",
                    "created_at": "2026-04-01T12:00:00Z",
                    "chat_messages": [
                        {
                            "uuid": "msg-1",
                            "sender": "human",
                            "text": (
                                "We should build Seed Signature as a standalone cryptographic verification layer "
                                "and we decided to keep every original source transcript immutable and verifiable."
                            ),
                            "created_at": "2026-04-01T12:00:00Z",
                        },
                        {
                            "uuid": "msg-2",
                            "sender": "assistant",
                            "text": "Agreed. Let us design the verification workflow and export bundle cleanly.",
                            "created_at": "2026-04-01T12:01:00Z",
                        },
                    ],
                }
            ]
        ).encode("utf-8")

        app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.com",
            data_dir=self.root / "hosted_data",
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        with TestClient(app, base_url="https://seedreflections.com") as client:
            r_signup = client.post(
                "/api/v2/auth/signup",
                json={"name": "Billy Test", "email": "billy@example.com", "password": "strong-password-123"},
            )
            self.assertEqual(r_signup.status_code, 201, r_signup.text)

            # 1. Upload Claude JSON export
            r_up = client.post(
                "/api/v2/imports/upload",
                files={"file": ("conversations.json", claude_payload, "application/json")},
            )
            self.assertEqual(r_up.status_code, 202, r_up.text)
            job_id = r_up.json()["job_id"]
            for _ in range(40):
                st = client.get(f"/api/v2/imports/jobs/{job_id}").json()
                if st.get("status") in {"complete", "failed"}:
                    break
                time.sleep(0.1)
            self.assertEqual(st["status"], "complete", st)

            # 2. Import ledger must include platform, conversation_count, and message_count (never None)
            r_ledger = client.get("/api/v2/imports/jobs")
            self.assertEqual(r_ledger.status_code, 200)
            imports = r_ledger.json().get("imports") or []
            self.assertTrue(len(imports) >= 1, r_ledger.json())
            first_imp = imports[0]
            self.assertEqual(first_imp["platform"], "claude")
            self.assertEqual(first_imp["conversation_count"], 1)
            self.assertEqual(first_imp["message_count"], 2)

            # 3. Analyze the conversation in tenant_archive_store -> produces pending candidates
            convs = client.get("/api/v2/conversations").json()["conversations"]
            cid = convs[0]["conversation_id"]
            ws_id = r_signup.json()["workspace_id"]
            analyzed = tenant_archive_store.analyze(ws_id, cid)
            self.assertGreater(analyzed["candidates_created"], 0, analyzed)

            # 4. Summary AND GET /api/v2/candidates must agree (no split-brain empty list!)
            r_sum = client.get("/api/v2/candidates/summary?status=pending")
            self.assertEqual(r_sum.status_code, 200, r_sum.text)
            pending_count = r_sum.json()["statuses"]["pending"]
            self.assertGreater(pending_count, 0)

            r_list = client.get("/api/v2/candidates?status=pending&limit=50&offset=0&sort=newest")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            list_data = r_list.json()
            self.assertEqual(list_data["total"], pending_count)
            self.assertEqual(len(list_data["candidates"]), pending_count)

            # 5. Accepting a candidate via POST /api/v2/candidates/{id}/review moves it into accepted & workspace
            first_cand_id = list_data["candidates"][0]["id"]
            r_acc = client.post(
                f"/api/v2/candidates/{first_cand_id}/review",
                json={"action": "accept", "title": "Seed Signature Verification Layer"},
            )
            self.assertEqual(r_acc.status_code, 200, r_acc.text)
            self.assertEqual(r_acc.json()["status"], "accepted")
            self.assertTrue(r_acc.json().get("seed_id") or r_acc.json().get("decision_id"))

            # Verify it now appears in /api/v2/workspace (Ideas & decisions)
            r_ws = client.get("/api/v2/workspace")
            self.assertEqual(r_ws.status_code, 200)
            ws_data = r_ws.json()
            all_titles = [s.get("title", "") for s in ws_data.get("seeds", [])] + [
                d.get("statement", "") for d in ws_data.get("decisions", [])
            ]
            self.assertIn("Seed Signature Verification Layer", all_titles)

            # 6. Auto-discovered project clusters endpoint works cleanly and stays workspace-scoped
            r_disc = client.get("/api/v2/projects/discover")
            self.assertEqual(r_disc.status_code, 200, r_disc.text)
            disc_data = r_disc.json()
            self.assertIn("clusters", disc_data)
            self.assertEqual(disc_data["total_conversations"], 1)


if __name__ == "__main__":
    unittest.main()
