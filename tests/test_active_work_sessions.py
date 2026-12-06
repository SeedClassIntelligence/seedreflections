"""End-to-end tests for Active Work threads (auto-titles, previews, pin/rename/delete, hosted tenant isolation)."""
from __future__ import annotations

import sys
import tempfile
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
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2
from support import remove_temp


class _EchoGateway(ModelGatewayV2):
    def __init__(self):
        super().__init__(monthly_budget_usd=50.0)

    def stream_chat(self, route, messages, tools, caller="workspace_stream"):
        yield GatewayEvent(kind="delta", text="Draft outline ready for your next milestone.")
        yield GatewayEvent(kind="done", prompt_tokens=12, completion_tokens=8, cost_usd=0.0)


class ActiveWorkSessionsTests(unittest.TestCase):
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

    def test_auto_title_preview_pin_rename_and_delete(self):
        app = create_app(
            mode="local",
            data_dir=self.root / "data",
            gateway=_EchoGateway(),
            legacy_platform_enabled=False,
        )
        with TestClient(app) as client:
            r1 = client.post(
                "/api/v2/work/stream",
                json={"prompt": "Build the Veteran Housing Program budget and 90-day milestone roadmap", "provider": "ollama", "model": "qwen2.5:7b"},
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertIn("Build the Veteran Housing Program", r1.text)

            r2 = client.post(
                "/api/v2/work/stream",
                json={"prompt": "Draft the investor pitch deck summary for Q2", "provider": "ollama", "model": "qwen2.5:7b"},
            )
            self.assertEqual(r2.status_code, 200, r2.text)

            listed = client.get("/api/v2/work/sessions")
            self.assertEqual(listed.status_code, 200)
            sessions = listed.json()["sessions"]
            self.assertEqual(len(sessions), 2)
            # Both have human-readable titles, turn_count == 2, and non-empty previews
            titles = [s["title"] for s in sessions]
            self.assertTrue(any("Veteran Housing Program" in t for t in titles), titles)
            self.assertTrue(any("investor pitch deck" in t for t in titles), titles)
            for s in sessions:
                self.assertEqual(s["turn_count"], 2)
                self.assertIn("Draft outline ready", s["preview"])
                self.assertFalse(s["pinned"])

            older = next(s for s in sessions if "Veteran Housing" in s["title"])

            # Pin and rename the older thread -> should float to index 0
            r_patch = client.patch(
                f"/api/v2/work/sessions/{older['id']}",
                json={"title": "Veteran Housing Master Plan", "pinned": True},
            )
            self.assertEqual(r_patch.status_code, 200, r_patch.text)
            self.assertEqual(r_patch.json()["session"]["title"], "Veteran Housing Master Plan")
            self.assertTrue(r_patch.json()["session"]["pinned"])

            after_pin = client.get("/api/v2/work/sessions").json()["sessions"]
            self.assertEqual(after_pin[0]["id"], older["id"])
            self.assertEqual(after_pin[0]["title"], "Veteran Housing Master Plan")
            self.assertTrue(after_pin[0]["pinned"])

            # Fetch individual session returns resolved title and turns
            r_get = client.get(f"/api/v2/work/sessions/{older['id']}")
            self.assertEqual(r_get.status_code, 200)
            self.assertEqual(r_get.json()["session"]["title"], "Veteran Housing Master Plan")
            self.assertEqual(len(r_get.json()["turns"]), 2)

            # Delete cleanly
            self.assertEqual(client.delete(f"/api/v2/work/sessions/{older['id']}").status_code, 200)
            self.assertEqual(client.get(f"/api/v2/work/sessions/{older['id']}").status_code, 404)

    def test_hosted_active_work_threads_enforce_auth_and_tenant_isolation(self):
        app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.com",
            data_dir=self.root / "hosted_data",
            gateway=_EchoGateway(),
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        with TestClient(app, base_url="https://seedreflections.com") as client:
            self.assertEqual(client.get("/api/v2/work/sessions").status_code, 401)
            self.assertEqual(client.patch("/api/v2/work/sessions/fake", json={"title": "X"}).status_code, 401)

            s_a = client.post(
                "/api/v2/auth/signup",
                json={"email": "alice-work@example.com", "password": "StrongPassword!123", "name": "Alice"},
            )
            self.assertEqual(s_a.status_code, 201, s_a.text)
            hdr_a = {"Authorization": f"Bearer {s_a.json()['access_token']}"}
            client.cookies.clear()

            s_b = client.post(
                "/api/v2/auth/signup",
                json={"email": "bob-work@example.com", "password": "StrongPassword!123", "name": "Bob"},
            )
            self.assertEqual(s_b.status_code, 201, s_b.text)
            hdr_b = {"Authorization": f"Bearer {s_b.json()['access_token']}"}
            client.cookies.clear()

            # Alice creates a private thread
            r_stream = client.post(
                "/api/v2/work/stream",
                headers=hdr_a,
                json={"prompt": "Alice private book chapter 1 outline", "provider": "ollama", "model": "qwen2.5:7b"},
            )
            self.assertEqual(r_stream.status_code, 200, r_stream.text)

            alice_sessions = client.get("/api/v2/work/sessions", headers=hdr_a).json()["sessions"]
            self.assertEqual(len(alice_sessions), 1)
            sid_a = alice_sessions[0]["id"]

            # Bob cannot list, read, rename/pin, or delete Alice's thread
            self.assertEqual(client.get("/api/v2/work/sessions", headers=hdr_b).json()["sessions"], [])
            self.assertEqual(client.get(f"/api/v2/work/sessions/{sid_a}", headers=hdr_b).status_code, 404)
            self.assertEqual(
                client.patch(f"/api/v2/work/sessions/{sid_a}", headers=hdr_b, json={"title": "Hijack"}).status_code,
                404,
            )
            self.assertEqual(client.delete(f"/api/v2/work/sessions/{sid_a}", headers=hdr_b).status_code, 404)


if __name__ == "__main__":
    unittest.main()
