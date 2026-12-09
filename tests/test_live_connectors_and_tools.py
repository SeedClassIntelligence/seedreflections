"""Tests for live GitHub (PAT + OAuth), Google Calendar, and Google Drive workspace tools."""
from __future__ import annotations

import base64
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

import archive_store
import auth_store
import spend_ledger
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelCallError, ModelGatewayV2, ModelRoute, ToolCall
from scia_connectors import default_connectors
from scia_connectors import live_tools
from support import remove_temp


class LiveConnectorsAndToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / "archive.db"
        self.p1 = patch.object(archive_store, "DB_PATH", self.db_path)
        self.p2 = patch.object(auth_store, "DB_PATH", self.db_path)
        self.p1.start()
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        remove_temp(self.temp)

    def test_google_env_fallback_configures_drive_and_calendar(self):
        connectors = default_connectors()
        app = create_app(mode="local", data_dir=self.root / "data", connector_adapters=connectors)
        env = {
            "SEED_REFLECTIONS_GOOGLE_CLIENT_ID": "sr-google-client-id",
            "SEED_REFLECTIONS_GOOGLE_CLIENT_SECRET": "sr-google-client-secret",
        }
        with patch.dict(os.environ, env, clear=False):
            for k in (
                "GOOGLE_DRIVE_CLIENT_ID",
                "GOOGLE_DRIVE_CLIENT_SECRET",
                "GOOGLE_CALENDAR_CLIENT_ID",
                "GOOGLE_CALENDAR_CLIENT_SECRET",
            ):
                os.environ.pop(k, None)
            with TestClient(app) as client:
                listed = {c["provider_id"]: c for c in client.get("/api/v2/connectors").json()["connectors"]}
                self.assertEqual(listed["google_drive"]["status"], "authorization_required")
                self.assertEqual(listed["google_calendar"]["status"], "authorization_required")

    def test_github_pat_connect_tools_and_disconnect_without_oauth_env(self):
        def fake_verify(token: str):
            if token == "ghp_valid_pat_1234567890":
                return {"login": "SeedClassIntelligence", "name": "Seed Class", "scopes": ["repo", "read:user"]}
            raise ValueError("GitHub rejected this token (HTTP 401).")

        connectors = default_connectors(github_verify_fn=fake_verify)
        app = create_app(mode="local", data_dir=self.root / "data", connector_adapters=connectors)
        with patch.dict(os.environ, {}, clear=False):
            for k in ("GITHUB_OAUTH_CLIENT_ID", "GITHUB_OAUTH_CLIENT_SECRET"):
                os.environ.pop(k, None)
            with TestClient(app) as client:
                # Bad PAT rejected with 400
                bad = client.post("/api/v2/connectors/github/token", json={"token": "ghp_invalid_token_999999"})
                self.assertEqual(bad.status_code, 400)

                # Valid PAT connects and never echoes token
                ok = client.post("/api/v2/connectors/github/token", json={"token": "ghp_valid_pat_1234567890"})
                self.assertEqual(ok.status_code, 200)
                body_str = json.dumps(ok.json())
                self.assertNotIn("ghp_valid_pat_1234567890", body_str)
                self.assertEqual(ok.json()["connector"]["status"], "connected")
                self.assertEqual(ok.json()["connector"]["auth_method"], "personal_access_token")
                self.assertIn("@SeedClassIntelligence", ok.json()["connector"]["detail"])

                # Read-only GitHub tools work with mocked GitHub API
                def fake_http_get(url: str, headers: dict[str, str], params=None):
                    self.assertEqual(headers.get("Authorization"), "Bearer ghp_valid_pat_1234567890")
                    if url.endswith("/user/repos"):
                        return 200, [
                            {
                                "full_name": "SeedClassIntelligence/seedreflections",
                                "private": True,
                                "description": "Own your AI memory",
                                "language": "Python",
                                "default_branch": "main",
                                "open_issues_count": 2,
                                "updated_at": "2026-12-09T12:00:00Z",
                                "html_url": "https://github.com/SeedClassIntelligence/seedreflections",
                            }
                        ]
                    if "/contents/README.md" in url:
                        return 200, {
                            "path": "README.md",
                            "sha": "abc123456789",
                            "size": 24,
                            "encoding": "base64",
                            "content": base64.b64encode(b"# SeedReflections\nLive!").decode("ascii"),
                            "html_url": "https://github.com/SeedClassIntelligence/seedreflections/blob/main/README.md",
                        }
                    if "/contents/bin.dat" in url:
                        return 200, {
                            "path": "bin.dat",
                            "size": 4,
                            "encoding": "base64",
                            "content": base64.b64encode(b"\x00\x01\x02\x03").decode("ascii"),
                        }
                    if url.endswith("/issues"):
                        return 200, [
                            {
                                "number": 42,
                                "title": "Ship live tools",
                                "state": "open",
                                "user": {"login": "SeedClassIntelligence"},
                                "labels": [{"name": "priority"}],
                                "updated_at": "2026-12-09T12:00:00Z",
                                "html_url": "https://github.com/SeedClassIntelligence/seedreflections/issues/42",
                                "body": "Connect GitHub and Calendar.",
                            }
                        ]
                    return 404, {"message": "Not Found"}

                repos = live_tools.github_list_repos("local", query="seed", http_get=fake_http_get)
                self.assertEqual(repos["count"], 1)
                self.assertEqual(repos["repositories"][0]["full_name"], "SeedClassIntelligence/seedreflections")

                readme = live_tools.github_read_file("local", repo="SeedClassIntelligence/seedreflections", path="README.md", http_get=fake_http_get)
                self.assertEqual(readme["kind"], "file")
                self.assertIn("SeedReflections", readme["content"])

                # Path traversal & binary file safety
                bad_path = live_tools.github_read_file("local", repo="SeedClassIntelligence/seedreflections", path="../secret.env", http_get=fake_http_get)
                self.assertIn("error", bad_path)
                bin_res = live_tools.github_read_file("local", repo="SeedClassIntelligence/seedreflections", path="bin.dat", http_get=fake_http_get)
                self.assertEqual(bin_res["kind"], "binary")
                self.assertIn("error", bin_res)

                issues = live_tools.github_list_issues("local", repo="SeedClassIntelligence/seedreflections", http_get=fake_http_get)
                self.assertEqual(issues["count"], 1)
                self.assertEqual(issues["items"][0]["number"], 42)

                # Disconnect clears credentials cleanly
                disc = client.post("/api/v2/connectors/github/disconnect")
                self.assertEqual(disc.status_code, 200)
                self.assertTrue(disc.json()["disconnected"])
                self.assertEqual(disc.json()["connector"]["status"], "configuration_required")

    def test_workspace_agent_invokes_connected_github_and_calendar_tools(self):
        def fake_exchange(token_url: str, form: dict[str, str]):
            return {
                "access_token": "CAL_ACCESS_TOKEN_123",
                "refresh_token": "CAL_REFRESH_TOKEN_123",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "https://www.googleapis.com/auth/calendar.readonly",
                "account_label": "billy@seedreflections.com",
            }

        def fake_verify(token: str):
            return {"login": "SeedClassIntelligence", "scopes": ["repo"]}

        step = {"n": 0}

        def fake_transport(route: ModelRoute, messages: list[dict], tools: list[dict] | None):
            step["n"] += 1
            tool_names = {t["name"] for t in (tools or [])}
            self.assertIn("github_list_repos", tool_names)
            self.assertIn("calendar_list_events", tool_names)
            if step["n"] == 1:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(id="call_cal", name="calendar_list_events", arguments={"days_ahead": 7}),
                )
                yield GatewayEvent(kind="done", prompt_tokens=100, completion_tokens=20)
            else:
                # Confirm tool result reached model context
                joined = json.dumps(messages)
                self.assertIn("Founder Strategy Sync", joined)
                yield GatewayEvent(kind="delta", text="You have Founder Strategy Sync scheduled.")
                yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=15)

        def fake_http_get(url: str, headers: dict[str, str], params=None):
            if "googleapis.com/calendar" in url:
                return 200, {
                    "items": [
                        {
                            "id": "ev_1",
                            "summary": "Founder Strategy Sync",
                            "start": {"dateTime": "2026-12-10T15:00:00Z"},
                            "end": {"dateTime": "2026-12-10T16:00:00Z"},
                            "status": "confirmed",
                        }
                    ]
                }
            return 200, []

        connectors = default_connectors(token_exchange_fn=fake_exchange, github_verify_fn=fake_verify)
        app = create_app(
            mode="local",
            data_dir=self.root / "data",
            connector_adapters=connectors,
            gateway=ModelGatewayV2(transport_fn=fake_transport),
        )
        env = {
            "SEED_REFLECTIONS_GOOGLE_CLIENT_ID": "g-cid",
            "SEED_REFLECTIONS_GOOGLE_CLIENT_SECRET": "g-sec",
        }
        with patch.dict(os.environ, env, clear=False), patch.object(live_tools, "_default_http_get", side_effect=fake_http_get):
            with TestClient(app) as client:
                self.assertEqual(
                    client.post("/api/v2/connectors/github/token", json={"token": "ghp_agent_test_12345678"}).status_code,
                    200,
                )
                start = client.post(
                    "/api/v2/connectors/google_calendar/authorize",
                    json={"redirect_uri": "http://127.0.0.1:8476/cb"},
                ).json()
                done = client.post(
                    "/api/v2/connectors/google_calendar/callback",
                    json={"state": start["state"], "code": "cal-code"},
                )
                self.assertEqual(done.status_code, 200)

                resp = client.post(
                    "/api/v2/work/stream",
                    json={"prompt": "What meetings are on my calendar?", "provider": "ollama", "model": "qwen2.5:7b", "billed": "own_key"},
                )
                self.assertEqual(resp.status_code, 200)
                self.assertIn("Founder Strategy Sync", resp.text)

    def test_hosted_github_pat_is_strictly_tenant_isolated(self):
        def fake_verify(token: str):
            return {"login": "tenant-a-user", "scopes": ["repo"]}

        connectors = default_connectors(github_verify_fn=fake_verify)
        with patch.dict(
            os.environ,
            {
                "SEED_REFLECTIONS_CREDENTIAL_MASTER_KEY": base64.urlsafe_b64encode(b"k" * 32).decode("ascii"),
                "ADMIN_PASSWORD": "AdminTestPassword!99",
            },
            clear=False,
        ):
            app = create_app(
                mode="hosted",
                public_origin="https://seedreflections.com",
                data_dir=self.root / "data",
                connector_adapters=connectors,
            )
            with TestClient(app, base_url="https://seedreflections.com") as client_a, TestClient(
                app, base_url="https://seedreflections.com"
            ) as client_b:
                r1 = client_a.post(
                    "/api/v2/auth/signup",
                    json={"email": "a@example.com", "password": "PasswordA123!", "name": "Alice"},
                )
                self.assertEqual(r1.status_code, 201)
                r2 = client_b.post(
                    "/api/v2/auth/signup",
                    json={"email": "b@example.com", "password": "PasswordB123!", "name": "Bob"},
                )
                self.assertEqual(r2.status_code, 201)

                conn_a = client_a.post("/api/v2/connectors/github/token", json={"token": "ghp_tenant_a_secret_12345"})
                self.assertEqual(conn_a.status_code, 200)

                listed_b = {c["provider_id"]: c for c in client_b.get("/api/v2/connectors").json()["connectors"]}
                self.assertNotEqual(listed_b["github"]["status"], "connected")
                repos_b = client_b.get("/api/v2/connectors/github/repos")
                self.assertEqual(repos_b.status_code, 400)

    def test_pre_send_build_provider_request_error_never_leaves_pending_spend(self):
        gw = ModelGatewayV2(monthly_budget_usd=50.0)
        route = ModelRoute(provider="openrouter", model="qwen/qwen3-32b", api_key="sk-or-v1-fake", billed="platform")
        with patch("scia_api.model_gateway_v2.build_provider_request", side_effect=KeyError("bad_schema")):
            with self.assertRaises(ModelCallError) as ctx:
                list(gw.stream_chat(route, [{"role": "user", "content": "hi"}], caller="test_pre_send"))
        self.assertFalse(ctx.exception.charge_unknown)
        self.assertEqual(spend_ledger.pending_calls(), [])


if __name__ == "__main__":
    unittest.main()
