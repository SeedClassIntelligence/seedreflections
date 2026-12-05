"""End-to-end tests for SSRF-safe Remote MCP Client, encrypted token storage, Workspace AI tool routing, and tenant isolation."""
from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import archive_store
import auth_store
import secret_store
import tenant_archive_store
import workspace_store
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall
from scia_runtime import mcp_client
from support import remove_temp


def _make_mock_mcp_transport(expected_token: str = "secret-mcp-token-9999"):
    """Real Streamable HTTP JSON-RPC 2.0 MCP server implemented as an httpx.MockTransport."""
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if expected_token and auth != f"Bearer {expected_token}":
            return httpx.Response(401, json={"error": "unauthorized"})
        body = json.loads(request.content.decode("utf-8"))
        calls.append({"method": body.get("method"), "session": request.headers.get("mcp-session-id")})
        method = body.get("method")
        req_id = body.get("id")
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-abc-123"},
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "MockNotebookLM", "version": "1.0.0"},
                    },
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {
                                "name": "query_notebook",
                                "description": "Search a NotebookLM research notebook.",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"query": {"type": "string"}},
                                    "required": ["query"],
                                },
                            }
                        ]
                    },
                },
            )
        if method == "tools/call":
            params = body.get("params") or {}
            q = (params.get("arguments") or {}).get("query", "")
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"NotebookLM hit for: {q}"}],
                        "isError": False,
                    },
                },
            )
        return httpx.Response(400, json={"error": f"unknown method {method}"})

    return httpx.MockTransport(handler), calls


class _FakeMcpCallingGateway(ModelGatewayV2):
    """Fake ModelGatewayV2 that invokes the first discovered MCP tool and then returns a final answer."""

    def __init__(self):
        super().__init__(monthly_budget_usd=50.0)
        self.seen_tool_names: list[str] = []
        self.turn = 0

    def stream_chat(self, route, messages, tools, caller="workspace_stream"):
        self.seen_tool_names = [t["name"] for t in tools]
        self.turn += 1
        if self.turn == 1:
            mcp_tools = [name for name in self.seen_tool_names if name.startswith("mcp__")]
            assert mcp_tools, f"Expected an mcp__ tool in {self.seen_tool_names}"
            yield GatewayEvent(
                kind="tool_call",
                tool_call=ToolCall(id="tc-1", name=mcp_tools[0], arguments={"query": "seed signature"}),
            )
            yield GatewayEvent(kind="done", prompt_tokens=10, completion_tokens=5, cost_usd=0.0)
            return
        last_user = messages[-1]["content"]
        yield GatewayEvent(kind="delta", text=f"Verified remote output: {last_user}")
        yield GatewayEvent(kind="done", prompt_tokens=15, completion_tokens=10, cost_usd=0.0)


class McpClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        db_file = self.root / "legacy_archive.db"
        master_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
        self.patches = [
            patch.object(archive_store, "DB_PATH", db_file),
            patch.object(auth_store, "DB_PATH", db_file),
            patch.object(secret_store, "DB_PATH", db_file),
            patch.object(tenant_archive_store, "DB_PATH", db_file),
            patch.object(workspace_store, "DB_PATH", db_file),
            patch.dict(os.environ, {"SEED_REFLECTIONS_CREDENTIAL_MASTER_KEY": master_key}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        remove_temp(self.temp)

    def test_ssrf_protection_blocks_internal_and_metadata_targets_in_hosted_mode(self):
        blocked_urls = [
            "http://169.254.169.254/latest/meta-data/",
            "https://169.254.169.254/mcp",
            "http://127.0.0.1:8476/mcp",
            "https://127.0.0.1/mcp",
            "https://10.0.0.1/mcp",
            "https://192.168.1.5/mcp",
            "https://[::1]/mcp",
            "https://localhost/mcp",
            "https://metadata.google.internal/computeMetadata/v1/",
            "http://mcp.notion.com/mcp",
            "https://user:pass@mcp.notion.com/mcp",
        ]
        for bad in blocked_urls:
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    mcp_client.validate_mcp_url(bad, mode="hosted")

        # DNS resolving to RFC1918 private IP must also be rejected
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.20.30.40", 443))]):
            with self.assertRaises(ValueError):
                mcp_client.validate_mcp_url("https://evil-rebind.example.com/mcp", mode="hosted")

        # Public IP DNS resolution is accepted
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            ok = mcp_client.validate_mcp_url("https://mcp.example.com/mcp", mode="hosted")
            self.assertEqual(ok, "https://mcp.example.com/mcp")

    def test_mcp_discovery_encrypted_token_and_workspace_ai_tool_call(self):
        transport, calls = _make_mock_mcp_transport(expected_token="secret-mcp-token-9999")

        # 1. Wrong/missing token reports honest needs_auth
        probe_unauth = mcp_client.discover_mcp_tools(
            "https://notebook.googleapis.com/mcp",
            token="wrong-token",
            mode="hosted",
            transport=transport,
        )
        self.assertEqual(probe_unauth["status"], "needs_auth")
        self.assertEqual(probe_unauth["tools"], [])

        # 2. Valid token discovers tools and stores encrypted credential without leaking plaintext
        created = mcp_client.add_server(
            "local",
            name="NotebookLM",
            url="https://notebook.googleapis.com/mcp",
            token="secret-mcp-token-9999",
            preset_id="notebooklm",
            mode="hosted",
            test_connection=True,
            transport=transport,
        )
        self.assertEqual(created["status"], "connected")
        self.assertEqual(created["tool_count"], 1)
        self.assertTrue(created["has_token"])
        self.assertEqual(created["token_hint"], "9999")
        self.assertNotIn("secret-mcp-token-9999", json.dumps(created))

        # Verify session header was propagated across initialize -> tools/list
        self.assertTrue(any(c["method"] == "tools/list" and c["session"] == "sess-abc-123" for c in calls))

        # 3. Direct call_mcp_tool executes cleanly
        res = mcp_client.call_mcp_tool(
            "local",
            created["id"],
            "query_notebook",
            {"query": "patent claims"},
            mode="hosted",
            transport=transport,
        )
        self.assertNotIn("error", res)
        self.assertIn("NotebookLM hit for: patent claims", res["content"])

        # 4. Pause hides tools from Workspace AI; re-enable restores them
        mcp_client.update_server("local", created["id"], enabled=False, mode="hosted")
        specs_paused, _, _ = mcp_client.build_workspace_mcp_tools("local")
        self.assertEqual(specs_paused, [])

        mcp_client.update_server("local", created["id"], enabled=True, mode="hosted")
        specs_active, dispatch_active, srv_names = mcp_client.build_workspace_mcp_tools("local")
        self.assertEqual(len(specs_active), 1)
        self.assertEqual(srv_names, ["NotebookLM"])
        self.assertTrue(specs_active[0]["name"].startswith("mcp__notebooklm_"))

        # 5. Full /api/v2/work/stream invokes the connected MCP tool end-to-end
        fake_gw = _FakeMcpCallingGateway()
        app = create_app(
            mode="local",
            data_dir=self.root / "data",
            gateway=fake_gw,
            legacy_platform_enabled=False,
        )
        orig_call = mcp_client.call_mcp_tool

        def _routed_call(ws_id, srv_id, tool_name, arguments, *, mode="local", **kwargs):
            return orig_call(ws_id, srv_id, tool_name, arguments, mode="hosted", transport=transport)

        with patch.object(mcp_client, "call_mcp_tool", side_effect=_routed_call):
            with TestClient(app) as client:
                r = client.post(
                    "/api/v2/work/stream",
                    json={"prompt": "Check NotebookLM for seed signature", "provider": "ollama", "model": "qwen2.5:7b"},
                )
                self.assertEqual(r.status_code, 200, r.text)
                body = r.text
                self.assertIn("Connected MCP tools: NotebookLM", body)
                self.assertIn("NotebookLM hit for: seed signature", body)
                self.assertIn("event: tool_call", body)
                self.assertIn("event: tool_result", body)

    def test_hosted_auth_and_cross_tenant_isolation(self):
        app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.com",
            data_dir=self.root / "hosted_data",
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        with TestClient(app, base_url="https://seedreflections.com") as client:
            # Unauthenticated rejected
            self.assertEqual(client.get("/api/v2/mcp/servers").status_code, 401)
            self.assertEqual(
                client.post("/api/v2/mcp/servers", json={"name": "X", "url": "https://mcp.notion.com/mcp"}).status_code,
                401,
            )

            # Sign up User A
            s_a = client.post(
                "/api/v2/auth/signup",
                json={"email": "alice-mcp@example.com", "password": "StrongPassword!123", "name": "Alice"},
            )
            self.assertEqual(s_a.status_code, 201, s_a.text)
            tok_a = s_a.json()["access_token"]
            hdr_a = {"Authorization": f"Bearer {tok_a}"}
            client.cookies.clear()

            # Sign up User B
            s_b = client.post(
                "/api/v2/auth/signup",
                json={"email": "bob-mcp@example.com", "password": "StrongPassword!123", "name": "Bob"},
            )
            self.assertEqual(s_b.status_code, 201, s_b.text)
            tok_b = s_b.json()["access_token"]
            hdr_b = {"Authorization": f"Bearer {tok_b}"}
            client.cookies.clear()

            # Hosted SSRF check via API returns 400
            r_ssrf = client.post(
                "/api/v2/mcp/servers",
                headers=hdr_a,
                json={"name": "Bad", "url": "http://169.254.169.254/mcp", "test_connection": False},
            )
            self.assertEqual(r_ssrf.status_code, 400)

            # User A connects a server with an encrypted token (DNS mocked to public IP)
            with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
                r_add = client.post(
                    "/api/v2/mcp/servers",
                    headers=hdr_a,
                    json={
                        "name": "Alice GitHub",
                        "url": "https://api.githubcopilot.com/mcp/",
                        "token": "ghp_alice_secret_7777",
                        "preset_id": "github",
                        "test_connection": False,
                    },
                )
            self.assertEqual(r_add.status_code, 201, r_add.text)
            srv_a = r_add.json()["server"]
            self.assertTrue(srv_a["has_token"])
            self.assertEqual(srv_a["token_hint"], "7777")
            self.assertNotIn("ghp_alice_secret_7777", r_add.text)

            # User B cannot see, discover, patch, or delete User A's server
            r_list_b = client.get("/api/v2/mcp/servers", headers=hdr_b)
            self.assertEqual(r_list_b.status_code, 200)
            self.assertEqual(r_list_b.json()["servers"], [])
            self.assertTrue(len(r_list_b.json()["catalog"]) >= 6)

            self.assertEqual(client.post(f"/api/v2/mcp/servers/{srv_a['id']}/discover", headers=hdr_b).status_code, 404)
            self.assertEqual(
                client.patch(f"/api/v2/mcp/servers/{srv_a['id']}", headers=hdr_b, json={"enabled": False}).status_code,
                404,
            )
            self.assertEqual(client.delete(f"/api/v2/mcp/servers/{srv_a['id']}", headers=hdr_b).status_code, 404)

            # User A can patch and delete cleanly
            r_patch_a = client.patch(f"/api/v2/mcp/servers/{srv_a['id']}", headers=hdr_a, json={"enabled": False})
            self.assertEqual(r_patch_a.status_code, 200)
            self.assertFalse(r_patch_a.json()["server"]["enabled"])
            self.assertEqual(client.delete(f"/api/v2/mcp/servers/{srv_a['id']}", headers=hdr_a).status_code, 200)


if __name__ == "__main__":
    unittest.main()
