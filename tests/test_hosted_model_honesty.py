"""Regression tests for honest hosted vs local model availability reporting."""
from __future__ import annotations

import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from scia_api.app import create_app


class HostedModelHonestyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_hosted_mode_without_keys_does_not_claim_local_qwen_default(self):
        clean_env = {
            "GEMINI_API_KEY": "",
            "ANTHROPIC_API_KEY": "",
            "OPENAI_API_KEY": "",
            "OLLAMA_HOST": "",
            "SEED_REFLECTIONS_PUBLIC_ORIGIN": "https://seedreflections.example",
        }
        with patch.dict(os.environ, clean_env):
            app = create_app(mode="hosted", data_dir=self.root / "hosted_data")
            with TestClient(app) as client:
                signup = client.post(
                    "/api/v2/auth/signup",
                    json={"name": "Honest Test", "email": f"honest-{secrets.token_hex(4)}@example.test", "password": "StrongPassword-2026!"},
                )
                self.assertEqual(signup.status_code, 201, signup.text)
                token = signup.json()["access_token"]
                resp = client.get("/api/v2/work/model-options", headers={"Authorization": f"Bearer {token}"})
                self.assertEqual(resp.status_code, 200, resp.text)
                data = resp.json()
                self.assertFalse(data["platform_ai"]["available"])
                self.assertEqual(data["platform_ai"]["default_provider"], "")
                self.assertEqual(data["platform_ai"]["default_model"], "")
                self.assertFalse(data["own_key"]["any_connected"])
                self.assertFalse(data["any_ready"])

    def test_local_mode_defaults_to_local_ollama(self):
        clean_env = {"GEMINI_API_KEY": "", "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": ""}
        with patch.dict(os.environ, clean_env):
            app = create_app(mode="local", data_dir=self.root / "local_data")
            with TestClient(app) as client:
                resp = client.get("/api/v2/work/model-options")
                self.assertEqual(resp.status_code, 200, resp.text)
                data = resp.json()
                self.assertTrue(data["platform_ai"]["available"])
                self.assertEqual(data["platform_ai"]["default_provider"], "ollama")
                self.assertEqual(data["platform_ai"]["default_model"], "qwen2.5:7b")
                self.assertTrue(data["any_ready"])


if __name__ == "__main__":
    unittest.main()
