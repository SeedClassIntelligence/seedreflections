"""Regression tests for JSON export upload (`POST /api/v2/imports/upload`), job polling, and Workspace extraction."""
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
from scia_api.app import create_app
from support import remove_temp


class JsonUploadEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        db_file = self.root / "legacy_archive.db"
        self.patches = [
            patch.object(archive_store, "DB_PATH", db_file),
            patch.object(auth_store, "DB_PATH", db_file),
            patch.object(tenant_archive_store, "DB_PATH", self.root / "tenant_archive.db"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        remove_temp(self.temp)

    def test_upload_json_export_polls_job_to_complete_and_indexes_conversations(self):
        payload = json.dumps(
            [
                {
                    "id": "conv-json-upload-1",
                    "title": "Founder JSON Export Proof",
                    "create_time": 1730000000,
                    "mapping": {
                        "n1": {
                            "message": {
                                "author": {"role": "user"},
                                "content": {"parts": ["We want every uploaded JSON export to index cleanly without 404."]},
                            }
                        },
                        "n2": {
                            "message": {
                                "author": {"role": "assistant"},
                                "content": {"parts": ["Confirmed: streaming upload and job polling are now unified."]},
                            }
                        },
                    },
                }
            ]
        ).encode("utf-8")

        app = create_app(mode="local", data_dir=self.root / "data", legacy_platform_enabled=True, legacy_data_bridge=True)
        with TestClient(app) as client:
            r_up = client.post(
                "/api/v2/imports/upload",
                files={"file": ("conversations.json", payload, "application/json")},
            )
            self.assertEqual(r_up.status_code, 202, r_up.text)
            job_id = r_up.json()["job_id"]
            self.assertTrue(job_id)

            final_job = None
            for _ in range(40):
                r_job = client.get(f"/api/v2/imports/jobs/{job_id}")
                self.assertEqual(r_job.status_code, 200, f"Polling uploaded job failed: {r_job.status_code} {r_job.text}")
                final_job = r_job.json()
                if final_job.get("status") in {"complete", "failed"}:
                    break
                time.sleep(0.1)

            self.assertIsNotNone(final_job)
            self.assertEqual(final_job["status"], "complete", final_job)

            # Import ledger lists the completed job
            r_ledger = client.get("/api/v2/imports/jobs")
            self.assertEqual(r_ledger.status_code, 200, r_ledger.text)
            ledger_data = r_ledger.json()
            self.assertTrue(any((j.get("id") or j.get("job_id")) == job_id for j in ledger_data["jobs"]))

            # Imported conversation is immediately searchable in /api/v2/conversations
            r_convs = client.get("/api/v2/conversations?q=Founder+JSON+Export+Proof")
            self.assertEqual(r_convs.status_code, 200, r_convs.text)
            titles = [c.get("title") for c in r_convs.json().get("conversations") or []]
            self.assertIn("Founder JSON Export Proof", titles)

            # Small JSON upload via Workspace extract-attachment also works cleanly
            r_att = client.post(
                "/api/v2/work/extract-attachment",
                files={"file": ("conversations.json", payload, "application/json")},
            )
            self.assertEqual(r_att.status_code, 200, r_att.text)
            self.assertIn("Founder JSON Export Proof", r_att.json()["text"])

            # Empty upload fails with 400
            r_empty = client.post(
                "/api/v2/imports/upload",
                files={"file": ("empty.json", b"", "application/json")},
            )
            self.assertEqual(r_empty.status_code, 400)

    def test_workspace_auth_reads_canonical_seedreflections_access_token_key(self):
        """Ensure AgentWorkspace and web API client read the canonical 'seedreflections_access_token'
        key written by auth.html / js/platform.js so hosted uploads never fail with 401."""
        aw_src = (ROOT / "web" / "src" / "embed" / "AgentWorkspace.tsx").read_text(encoding="utf-8")
        api_src = (ROOT / "web" / "src" / "lib" / "api.ts").read_text(encoding="utf-8")
        self.assertIn("seedreflections_access_token", aw_src)
        self.assertIn("seedreflections_access_token", api_src)

    def test_hosted_login_sets_session_cookie_and_claude_json_uploads_end_to_end(self):
        """Hosted mode sets HttpOnly seedreflections_session cookie on signup/login,
        accepts Claude conversations.json upload, and clears the cookie on logout."""
        claude_payload = json.dumps(
            [
                {
                    "uuid": "claude-conv-001",
                    "name": "Readable Claude Export Verification",
                    "created_at": "2026-01-10T10:00:00Z",
                    "updated_at": "2026-01-10T10:05:00Z",
                    "chat_messages": [
                        {
                            "uuid": "msg-1",
                            "sender": "human",
                            "text": "Turn this unreadable Claude JSON export into a searchable human archive.",
                            "created_at": "2026-01-10T10:00:00Z",
                        },
                        {
                            "uuid": "msg-2",
                            "sender": "assistant",
                            "text": "Every message is now indexed and readable in your SeedReflections Library.",
                            "created_at": "2026-01-10T10:01:00Z",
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
            # Unauthenticated upload is strictly rejected with 401
            r_unauth = client.post(
                "/api/v2/imports/upload",
                files={"file": ("conversations.json", claude_payload, "application/json")},
            )
            self.assertEqual(r_unauth.status_code, 401)

            # Signup sets HttpOnly session cookie
            r_signup = client.post(
                "/api/v2/auth/signup",
                json={"name": "Founder Test", "email": "founder@example.com", "password": "strong-password-123"},
            )
            self.assertEqual(r_signup.status_code, 201, r_signup.text)
            self.assertIn("seedreflections_session=", r_signup.headers.get("set-cookie", ""))

            # Session endpoint authenticates via the cookie alone (no Authorization header needed)
            r_sess = client.get("/api/v2/session")
            self.assertEqual(r_sess.status_code, 200)
            self.assertTrue(r_sess.json()["session"]["authenticated"])

            # Upload Claude export using session cookie and poll to complete
            r_up = client.post(
                "/api/v2/imports/upload",
                files={"file": ("conversations.json", claude_payload, "application/json")},
            )
            self.assertEqual(r_up.status_code, 202, r_up.text)
            job_id = r_up.json()["job_id"]
            final_job = None
            for _ in range(40):
                r_job = client.get(f"/api/v2/imports/jobs/{job_id}")
                self.assertEqual(r_job.status_code, 200, r_job.text)
                final_job = r_job.json()
                if final_job.get("status") in {"complete", "failed"}:
                    break
                time.sleep(0.1)
            self.assertIsNotNone(final_job)
            self.assertEqual(final_job["status"], "complete", final_job)

            r_convs = client.get("/api/v2/conversations?q=Readable+Claude+Export")
            self.assertEqual(r_convs.status_code, 200, r_convs.text)
            titles = [c.get("title") for c in r_convs.json().get("conversations") or []]
            self.assertIn("Readable Claude Export Verification", titles)

            # Logout clears the session cookie
            r_out = client.post("/api/v2/auth/logout")
            self.assertEqual(r_out.status_code, 200)
            self.assertIn("Max-Age=0", r_out.headers.get("set-cookie", ""))


if __name__ == "__main__":
    unittest.main()
