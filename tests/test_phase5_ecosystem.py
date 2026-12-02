"""Phase 5 tests: OAuthConnector portability (Drive + GitHub), RFC 9728 MCP discovery, Seed Signature bridge, and release_check.py."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

import archive_store
import release_check
from scia_api.app import create_app
from scia_connectors import default_connectors
from support import remove_temp


class OAuthConnectorPortabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_patch = patch.object(archive_store, "DB_PATH", self.root / "archive.db")
        self.db_patch.start()

    def tearDown(self):
        self.db_patch.stop()
        remove_temp(self.temp)

    def test_google_drive_and_github_share_one_pkce_lifecycle_with_no_token_leaks(self):
        exchanged_calls: list[tuple[str, dict]] = []

        def fake_exchange(token_url: str, form: dict[str, str]):
            exchanged_calls.append((token_url, dict(form)))
            return {
                "access_token": f"SECRET_ACCESS_{len(exchanged_calls)}",
                "refresh_token": f"SECRET_REFRESH_{len(exchanged_calls)}",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "read:user repo:status" if "github" in token_url else "https://www.googleapis.com/auth/drive.readonly",
                "account_label": "founder@seedreflections.com",
            }

        connectors = default_connectors(token_exchange_fn=fake_exchange)
        app = create_app(mode="local", data_dir=self.root / "data", connector_adapters=connectors)

        # 1. Unconfigured providers honestly report configuration_required
        with patch.dict(os.environ, {}, clear=False):
            for k in ("GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET", "GITHUB_OAUTH_CLIENT_ID", "GITHUB_OAUTH_CLIENT_SECRET"):
                os.environ.pop(k, None)
            with TestClient(app) as client:
                listed = {c["provider_id"]: c for c in client.get("/api/v2/connectors").json()["connectors"]}
                self.assertEqual(listed["google_drive"]["status"], "configuration_required")
                self.assertEqual(listed["github"]["status"], "configuration_required")
                self.assertEqual(
                    client.post("/api/v2/connectors/github/authorize", json={"redirect_uri": "http://127.0.0.1:8476/cb"}).status_code,
                    503,
                )

        # 2. Configure BOTH Google Drive and GitHub and prove identical PKCE lifecycle
        env = {
            "GOOGLE_DRIVE_CLIENT_ID": "drive-client-id",
            "GOOGLE_DRIVE_CLIENT_SECRET": "drive-client-secret",
            "GITHUB_OAUTH_CLIENT_ID": "gh-client-id",
            "GITHUB_OAUTH_CLIENT_SECRET": "gh-client-secret",
        }
        with patch.dict(os.environ, env, clear=False):
            with TestClient(app) as client:
                for provider in ("google_drive", "github"):
                    start = client.post(
                        f"/api/v2/connectors/{provider}/authorize",
                        json={"redirect_uri": "http://127.0.0.1:8476/oauth/callback"},
                    )
                    self.assertEqual(start.status_code, 200)
                    auth_data = start.json()
                    self.assertIn("code_challenge=", auth_data["authorize_url"])
                    self.assertIn("code_challenge_method=S256", auth_data["authorize_url"])

                    # Complete callback
                    done = client.post(
                        f"/api/v2/connectors/{provider}/callback",
                        json={"state": auth_data["state"], "code": f"auth-code-{provider}"},
                    )
                    self.assertEqual(done.status_code, 200)
                    body_text = json.dumps(done.json())
                    self.assertEqual(done.json()["connector"]["status"], "connected")
                    self.assertNotIn("SECRET_ACCESS_", body_text)
                    self.assertNotIn("SECRET_REFRESH_", body_text)

                    # Replaying the exact same state MUST fail (400)
                    replay = client.post(
                        f"/api/v2/connectors/{provider}/callback",
                        json={"state": auth_data["state"], "code": f"auth-code-{provider}"},
                    )
                    self.assertEqual(replay.status_code, 400)

                    # Disconnect revokes credentials cleanly
                    disc = client.post(f"/api/v2/connectors/{provider}/disconnect")
                    self.assertEqual(disc.status_code, 200)
                    self.assertTrue(disc.json()["disconnected"])
                    self.assertEqual(disc.json()["connector"]["status"], "authorization_required")


class McpOAuthDiscoveryAndSignatureBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        remove_temp(self.temp)

    def test_mcp_exposes_rfc9728_protected_resource_metadata(self):
        app = create_app(mode="hosted", public_origin="https://seedreflections.com", data_dir=self.root / "data")
        with TestClient(app) as client:
            for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertEqual(data["resource"], "https://seedreflections.com/mcp")
                self.assertIn("archive:read", data["scopes_supported"])
                self.assertIn("artifact:draft", data["scopes_supported"])

            unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertEqual(unauth.status_code, 401)
            self.assertIn("resource_metadata=", unauth.headers.get("www-authenticate", ""))

    def test_seed_signature_digest_bridge_binds_exact_artifact_sha256_and_detects_edits(self):
        received = {}

        class MockAuthority(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                received["key"] = self.headers.get("X-Platform-API-Key")
                received["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                port = self.server.server_address[1]
                reply = json.dumps({
                    "signatureId": "sig_bridge_998877",
                    "certificateUrl": f"http://127.0.0.1:{port}/certs/sig_bridge_998877",
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *_args):
                pass

        srv = HTTPServer(("127.0.0.1", 0), MockAuthority)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            app = create_app(mode="local", data_dir=self.root / "sig_data")
            with patch.dict(
                os.environ,
                {
                    "SEED_SIGNATURE_API_URL": f"http://127.0.0.1:{port}",
                    "SEED_SIGNATURE_PLATFORM_API_KEY": "plat_secret_123",
                },
            ):
                with TestClient(app) as client:
                    art = client.post(
                        "/api/v2/artifacts",
                        json={"kind": "brief", "title": "Board Brief", "content_md": "# Signed Brief\nExact text."},
                    ).json()["artifact"]
                    signed = client.post(f"/api/v2/artifacts/{art['id']}/signature/bridge")
                    self.assertEqual(signed.status_code, 200)
                    self.assertEqual(received["key"], "plat_secret_123")
                    self.assertEqual(received["body"]["content_sha256"], art["content_sha256"])
                    self.assertEqual(signed.json()["artifact"]["signature_state"], "signed_valid")

                    # Editing after signing deterministically flips signature_state to signed_then_edited
                    edited = client.put(
                        f"/api/v2/artifacts/{art['id']}",
                        json={"title": "Board Brief", "content_md": "# Signed Brief\nModified after signing."},
                    )
                    self.assertEqual(edited.status_code, 200)
                    self.assertEqual(edited.json()["artifact"]["signature_state"], "signed_then_edited")
        finally:
            srv.shutdown()
            srv.server_close()


class ReleaseGateProbeTests(unittest.TestCase):
    def test_release_check_verifies_hsts_security_headers_and_hosted_auth_boundary(self):
        def healthy_https(url: str, _timeout: float):
            hdrs = {
                "x-frame-options": "DENY",
                "x-content-type-options": "nosniff",
                "referrer-policy": "no-referrer",
                "strict-transport-security": "max-age=31536000; includeSubDomains",
            }
            if url.endswith("/api/v2/readiness"):
                return 200, hdrs, json.dumps({"ready": True, "mode": "hosted", "checks": [{"name": "db", "passed": True, "detail": "ok"}]}).encode()
            if url.endswith("/api/v2/conversations"):
                return 401, hdrs, b'{"detail":"Authentication required"}'
            return 404, hdrs, b"{}"

        ok = release_check.run_release_checks("https://seedreflections.com", fetch_fn=healthy_https)
        self.assertTrue(ok["ready"])

        # Missing HSTS or unauthenticated 200 on /conversations MUST fail closed
        def insecure_https(url: str, _timeout: float):
            hdrs = {"x-frame-options": "DENY", "x-content-type-options": "nosniff", "referrer-policy": "no-referrer"}
            if url.endswith("/api/v2/readiness"):
                return 200, hdrs, json.dumps({"ready": True, "mode": "hosted", "checks": []}).encode()
            if url.endswith("/api/v2/conversations"):
                return 200, hdrs, b'{"conversations":[]}'
            return 404, hdrs, b"{}"

        bad = release_check.run_release_checks("https://seedreflections.com", fetch_fn=insecure_https)
        self.assertFalse(bad["ready"])
        failed = {c["name"] for c in bad["checks"] if not c["passed"]}
        self.assertIn("https_hsts", failed)
        self.assertIn("hosted_auth_boundary", failed)


if __name__ == "__main__":
    unittest.main()
