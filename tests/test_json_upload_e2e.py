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
import tenant_archive_store
from scia_api.app import create_app
from support import remove_temp


class JsonUploadEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patches = [
            patch.object(archive_store, "DB_PATH", self.root / "legacy_archive.db"),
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


if __name__ == "__main__":
    unittest.main()
