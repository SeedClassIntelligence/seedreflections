"""End-to-end tests for SeedReflections Built-in & Custom Workspace Skills engine and tenant isolation."""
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
from scia_runtime import skills as skills_engine
from support import remove_temp


class SkillsEngineTests(unittest.TestCase):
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

    def test_builtin_and_custom_skills_crud_and_prompt_block(self):
        app = create_app(mode="local", data_dir=self.root / "data", legacy_platform_enabled=True, legacy_data_bridge=True)
        with TestClient(app) as client:
            r_list = client.get("/api/v2/skills")
            self.assertEqual(r_list.status_code, 200)
            skills = r_list.json()["skills"]
            ids = {s["id"] for s in skills}
            self.assertIn("ui_web_design", ids)
            self.assertIn("code_architect", ids)
            self.assertIn("seed_recovery", ids)

            # Built-in skill cannot be deleted
            self.assertEqual(client.delete("/api/v2/skills/ui_web_design").status_code, 400)

            # Create custom workspace skill
            r_create = client.post(
                "/api/v2/skills",
                json={
                    "name": "Grant Proposal Specialist",
                    "category": "Strategy",
                    "description": "Structures federal and state grant applications with compliance checklists.",
                    "instructions": "Always structure grant drafts with Need Statement, Program Design, Budget Justification, and Evaluation Metrics.",
                },
            )
            self.assertEqual(r_create.status_code, 201, r_create.text)
            created = r_create.json()["skill"]
            self.assertFalse(created["builtin"])
            self.assertTrue(created["id"].startswith("custom_"))

            # Prompt block resolves both built-in and custom skills cleanly
            resolved = skills_engine.resolve_active_skills("local", ["ui_web_design", created["id"], "nonexistent_id"])
            self.assertEqual([s["id"] for s in resolved], ["ui_web_design", created["id"]])
            block = skills_engine.build_skills_prompt_block(resolved)
            self.assertIn("UI & Web Design", block)
            self.assertIn("Budget Justification", block)

            # Delete custom skill
            r_del = client.delete(f"/api/v2/skills/{created['id']}")
            self.assertEqual(r_del.status_code, 200)
            self.assertEqual(client.delete(f"/api/v2/skills/{created['id']}").status_code, 404)

    def test_hosted_skills_enforce_auth_and_tenant_isolation(self):
        app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.com",
            data_dir=self.root / "hosted_data",
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        with TestClient(app, base_url="https://seedreflections.com") as anon:
            self.assertEqual(anon.get("/api/v2/skills").status_code, 401)

        with TestClient(app, base_url="https://seedreflections.com") as client_a, TestClient(
            app, base_url="https://seedreflections.com"
        ) as client_b:
            self.assertEqual(
                client_a.post(
                    "/api/v2/auth/signup",
                    json={"name": "Owner A", "email": "skilla@example.com", "password": "strong-password-123"},
                ).status_code,
                201,
            )
            self.assertEqual(
                client_b.post(
                    "/api/v2/auth/signup",
                    json={"name": "Owner B", "email": "skillb@example.com", "password": "strong-password-456"},
                ).status_code,
                201,
            )

            r_a = client_a.post(
                "/api/v2/skills",
                json={
                    "name": "Private Founder Playbook",
                    "category": "Private",
                    "instructions": "Use private internal metrics and formatting rules for Owner A only.",
                },
            )
            self.assertEqual(r_a.status_code, 201)
            skill_a_id = r_a.json()["skill"]["id"]

            # Owner B cannot see or delete Owner A's custom skill
            b_ids = {s["id"] for s in client_b.get("/api/v2/skills").json()["skills"]}
            self.assertNotIn(skill_a_id, b_ids)
            self.assertEqual(client_b.delete(f"/api/v2/skills/{skill_a_id}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
