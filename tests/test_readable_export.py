"""End-to-end tests for human-readable conversation and Library exports (HTML, Markdown, offline ZIP)."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import time
import unittest
import zipfile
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


def _wait_for_job(client: TestClient, job_id: str) -> dict:
    for _ in range(40):
        resp = client.get(f"/api/v2/imports/jobs/{job_id}")
        if resp.status_code == 200:
            data = resp.json()
            if data.get("status") in {"complete", "failed"}:
                return data
        time.sleep(0.1)
    raise AssertionError(f"Import job {job_id} did not finish in time")


class ReadableExportTests(unittest.TestCase):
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

    def test_single_conversation_and_library_readable_exports_local(self):
        claude_payload = json.dumps(
            [
                {
                    "uuid": "claude-readable-1",
                    "name": "Quarterly Plan <script>alert(1)</script>",
                    "created_at": "2026-03-15T14:30:00Z",
                    "chat_messages": [
                        {
                            "uuid": "m1",
                            "sender": "human",
                            "text": "Help me organize <b>this messy project</b> into milestones.",
                            "created_at": "2026-03-15T14:30:00Z",
                        },
                        {
                            "uuid": "m2",
                            "sender": "assistant",
                            "text": "Here are three clear milestones for your rollout.",
                            "created_at": "2026-03-15T14:31:00Z",
                        },
                    ],
                },
                {
                    "uuid": "claude-readable-2",
                    "name": "Gardening Notes",
                    "created_at": "2026-04-01T09:00:00Z",
                    "chat_messages": [
                        {
                            "uuid": "m3",
                            "sender": "human",
                            "text": "When should I plant heirloom tomatoes?",
                            "created_at": "2026-04-01T09:00:00Z",
                        },
                    ],
                },
            ]
        ).encode("utf-8")

        app = create_app(mode="local", data_dir=self.root / "data", legacy_platform_enabled=True, legacy_data_bridge=True)
        with TestClient(app) as client:
            r_up = client.post(
                "/api/v2/imports/upload",
                files={"file": ("conversations.json", claude_payload, "application/json")},
            )
            self.assertEqual(r_up.status_code, 202, r_up.text)
            job = _wait_for_job(client, r_up.json()["job_id"])
            self.assertEqual(job["status"], "complete", job)

            convs = client.get("/api/v2/conversations").json()["conversations"]
            self.assertEqual(len(convs), 2)
            plan_conv = next(c for c in convs if "Quarterly Plan" in c["title"])
            cid = plan_conv["conversation_id"]

            # 1. Single conversation HTML export (XSS-safe + printable)
            r_html = client.get(f"/api/v2/conversations/{cid}/export?format=html")
            self.assertEqual(r_html.status_code, 200)
            self.assertIn("text/html", r_html.headers["content-type"])
            self.assertIn(".html", r_html.headers["content-disposition"])
            body = r_html.text
            self.assertNotIn("<script>alert(1)</script>", body)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
            self.assertIn("&lt;b&gt;this messy project&lt;/b&gt;", body)
            self.assertIn("You", body)
            self.assertIn("Assistant", body)
            self.assertIn("Print / Save as PDF", body)

            # 2. Single conversation Markdown export
            r_md = client.get(f"/api/v2/conversations/{cid}/export?format=md")
            self.assertEqual(r_md.status_code, 200)
            self.assertIn("text/markdown", r_md.headers["content-type"])
            self.assertIn("# Quarterly Plan", r_md.text)
            self.assertIn("### 1. You", r_md.text)
            self.assertIn("### 2. Assistant", r_md.text)
            self.assertIn("Here are three clear milestones", r_md.text)

            # 3. Full Library offline readable ZIP
            r_zip = client.get("/api/v2/conversations/export?format=zip")
            self.assertEqual(r_zip.status_code, 200)
            self.assertIn("application/zip", r_zip.headers["content-type"])
            with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
                names = zf.namelist()
                self.assertIn("index.html", names)
                self.assertIn("README.txt", names)
                html_pages = [n for n in names if n.startswith("pages/") and n.endswith(".html")]
                md_pages = [n for n in names if n.startswith("markdown/") and n.endswith(".md")]
                self.assertEqual(len(html_pages), 2)
                self.assertEqual(len(md_pages), 2)
                index_html = zf.read("index.html").decode("utf-8")
                self.assertIn("Gardening Notes", index_html)
                self.assertNotIn("<script>alert(1)</script>", index_html)
                sample_page = zf.read(html_pages[0]).decode("utf-8")
                self.assertIn("../index.html", sample_page)

            # 4. Filtered Library Markdown book
            r_book = client.get("/api/v2/conversations/export?format=md&q=tomatoes")
            self.assertEqual(r_book.status_code, 200)
            self.assertIn("Gardening Notes", r_book.text)
            self.assertNotIn("Quarterly Plan", r_book.text)

    def test_hosted_readable_export_enforces_auth_and_tenant_isolation(self):
        payload_a = json.dumps(
            [
                {
                    "uuid": "tenant-a-conv",
                    "name": "Tenant A Private Strategy",
                    "chat_messages": [{"uuid": "a1", "sender": "human", "text": "Secret roadmap alpha."}],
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
        with TestClient(app, base_url="https://seedreflections.com") as client_anon:
            self.assertEqual(client_anon.get("/api/v2/conversations/export").status_code, 401)

        with TestClient(app, base_url="https://seedreflections.com") as client_a, TestClient(
            app, base_url="https://seedreflections.com"
        ) as client_b:
            r_a = client_a.post(
                "/api/v2/auth/signup",
                json={"name": "User A", "email": "usera@example.com", "password": "strong-password-123"},
            )
            self.assertEqual(r_a.status_code, 201)
            r_b = client_b.post(
                "/api/v2/auth/signup",
                json={"name": "User B", "email": "userb@example.com", "password": "strong-password-456"},
            )
            self.assertEqual(r_b.status_code, 201)

            r_up = client_a.post(
                "/api/v2/imports/upload",
                files={"file": ("conversations.json", payload_a, "application/json")},
            )
            self.assertEqual(r_up.status_code, 202)
            self.assertEqual(_wait_for_job(client_a, r_up.json()["job_id"])["status"], "complete")

            cid_a = client_a.get("/api/v2/conversations").json()["conversations"][0]["conversation_id"]

            # User A can download their own conversation
            self.assertEqual(client_a.get(f"/api/v2/conversations/{cid_a}/export?format=md").status_code, 200)

            # User B CANNOT download User A's conversation or see it in User B's Library export
            self.assertEqual(client_b.get(f"/api/v2/conversations/{cid_a}/export?format=md").status_code, 404)
            r_b_md = client_b.get("/api/v2/conversations/export?format=md")
            self.assertEqual(r_b_md.status_code, 200)
            self.assertNotIn("Secret roadmap alpha", r_b_md.text)


if __name__ == "__main__":
    unittest.main()
