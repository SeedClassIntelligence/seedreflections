"""Tests for SeedBridge Anywhere (self-contained CLI-to-Cloud sync engine + CLI commands)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from click.testing import CliRunner
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CLI_ROOT = ROOT / "cli"
if str(CLI_ROOT) not in sys.path:
    sys.path.insert(0, str(CLI_ROOT))

import archive_store
import integration_store
from cli_anything.seedreflections.core import seedbridge_anywhere as sb_anywhere
from cli_anything.seedreflections.seedreflections_cli import cli
from scia_api.app import create_app


class SeedBridgeAnywhereTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.bridge_home = self.base / "bridge_home"
        self.session_file = self.base / "cli_session.json"
        self.legacy_db = self.base / "legacy_archive.db"
        self.env_patch = patch.dict(
            os.environ,
            {
                "SEEDBRIDGE_HOME": str(self.bridge_home),
                "SEED_REFLECTIONS_DATA_DIR": str(self.base / "data"),
            },
        )
        self.env_patch.start()
        self.db_patch = patch.object(archive_store, "DB_PATH", self.legacy_db)
        self.db_patch.start()
        self.int_db_patch = patch.object(integration_store, "DB_PATH", self.legacy_db)
        self.int_db_patch.start()
        archive_store.initialize()
        integration_store.initialize()

        self.app = create_app(
            mode="local",
            data_dir=self.base / "unified_data",
            legacy_platform_enabled=True,
            legacy_data_bridge=True,
        )
        self.test_client = TestClient(self.app, base_url="http://127.0.0.1:18476")
        self.transport = self.test_client._transport
        self.runner = CliRunner()

    def tearDown(self) -> None:
        self.test_client.close()
        self.int_db_patch.stop()
        self.db_patch.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    def _invoke(self, *args: str):
        return self.runner.invoke(
            cli,
            ["--json", "--server", "http://127.0.0.1:18476", "--session-file", str(self.session_file), *args],
            obj=SimpleNamespace(_test_transport=self.transport),
            catch_exceptions=False,
        )

    def test_end_to_end_create_token_pair_authorize_push_watch_sse_and_disconnect(self) -> None:
        # 1. Mint scoped sr_live_ token and pair automatically in one command.
        with patch.object(sb_anywhere, "_windows_protect", lambda raw: b"dpapi-enc:" + raw), patch.object(
            sb_anywhere, "_windows_unprotect", lambda raw: raw.removeprefix(b"dpapi-enc:")
        ):
            res = self._invoke("seedbridge", "create-token", "--name", "Founder Laptop", "--provider", "codex", "--pair")
            self.assertEqual(res.exit_code, 0, res.output)
            payload = json.loads(res.output)
            token = payload["integration"]["token"]
            self.assertTrue(token.startswith("sr_live_"))
            self.assertEqual(payload["paired"]["status"], "paired")

            # Raw token must NEVER be stored plaintext in config.json on Windows.
            cfg_raw = sb_anywhere._config_path().read_text(encoding="utf-8")
            self.assertNotIn(token, cfg_raw)

            # 2. Prepare a realistic Codex JSONL session folder.
            codex_dir = self.base / "codex_sessions"
            codex_dir.mkdir()
            session_file = codex_dir / "rollout-001.jsonl"
            session_file.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "session_meta", "payload": {"type": "session_meta", "id": "codex-anywhere-1", "cwd": "C:/work"}}),
                        json.dumps({"type": "message", "payload": {"type": "message", "role": "user", "content": "Ship SeedBridge Anywhere."}}),
                        json.dumps({"type": "message", "payload": {"type": "message", "role": "assistant", "content": "Paired and synced securely."}}),
                    ]
                ),
                encoding="utf-8",
            )

            # 3. Preview without --authorize must NOT connect or upload.
            preview_res = self._invoke("seedbridge", "connect", "codex", str(codex_dir))
            self.assertEqual(preview_res.exit_code, 0, preview_res.output)
            preview_json = json.loads(preview_res.output)
            self.assertFalse(preview_json["connected"])
            self.assertTrue(preview_json["authorization_required"])
            self.assertEqual(preview_json["count"], 1)

            # 4. Explicit --authorize persists read-only source.
            auth_res = self._invoke("seedbridge", "connect", "codex", str(codex_dir), "--authorize")
            self.assertEqual(auth_res.exit_code, 0, auth_res.output)
            auth_json = json.loads(auth_res.output)
            self.assertTrue(auth_json["connected"])
            source_id = auth_json["source"]["id"]

            # 5. Dry-run reports 1 pending file without uploading.
            dry_res = self._invoke("seedbridge", "push", "--dry-run")
            self.assertEqual(dry_res.exit_code, 0, dry_res.output)
            dry_json = json.loads(dry_res.output)
            self.assertEqual(dry_json["status"], "dry_run")
            self.assertEqual(dry_json["sources"][0]["files_pending"], 1)
            self.assertEqual(dry_json["total_synced"], 0)

            # 6. Real push delivers file, emits SSE archive.updated, and surfaces in GET /api/v2/conversations.
            push_res = self._invoke("seedbridge", "push")
            self.assertEqual(push_res.exit_code, 0, push_res.output)
            push_json = json.loads(push_res.output)
            self.assertEqual(push_json["status"], "complete")
            self.assertEqual(push_json["total_synced"], 1)
            self.assertEqual(push_json["total_failed"], 0)

            # Verify SSE event bus received archive.updated for local workspace.
            history = self.app.state.runtime.event_bus.recent("local")
            self.assertTrue(
                any(ev.event_type == "archive.updated" and ev.payload.get("source") == "seedbridge_anywhere" for ev in history),
                f"Expected archive.updated SSE event, got: {[ev.event_type for ev in history]}",
            )

            # Verify unified conversations API immediately sees the pushed session!
            convs_resp = self.test_client.get("/api/v2/conversations")
            self.assertEqual(convs_resp.status_code, 200)
            convs = convs_resp.json()["conversations"]
            self.assertTrue(any("Ship SeedBridge Anywhere" in (c.get("title") or "") for c in convs))

            # 7. Second push is a clean no-op (SHA-256 dedup).
            push2 = json.loads(self._invoke("seedbridge", "push").output)
            self.assertEqual(push2["total_synced"], 0)
            self.assertEqual(push2["total_unchanged"], 1)

            # 8. Appending a new turn triggers watch --once to push the updated file!
            with session_file.open("a", encoding="utf-8") as fh:
                fh.write("\n" + json.dumps({"type": "message", "payload": {"type": "message", "role": "user", "content": "Follow-up turn live."}}))

            watch_res = self._invoke("seedbridge", "watch", "--once", "--interval", "0.2")
            self.assertEqual(watch_res.exit_code, 0, watch_res.output)
            watch_json = json.loads(watch_res.output)
            self.assertEqual(watch_json["cycles"], 1)
            self.assertEqual(watch_json["total_synced"], 1)

            # 9. Status, disconnect (by prefix), and unpair work cleanly.
            status_json = json.loads(self._invoke("seedbridge", "status").output)
            self.assertTrue(status_json["paired"])
            self.assertEqual(status_json["synced_files_tracked"], 1)

            disc_res = self._invoke("seedbridge", "disconnect", source_id[:8])
            self.assertEqual(disc_res.exit_code, 0, disc_res.output)
            self.assertEqual(json.loads(disc_res.output)["status"], "disconnected")

            unpair_res = self._invoke("seedbridge", "unpair")
            self.assertEqual(unpair_res.exit_code, 0, unpair_res.output)
            self.assertFalse(json.loads(self._invoke("seedbridge", "status").output)["paired"])

    def test_security_rejects_remote_http_home_dir_and_fail_closed_token_storage(self) -> None:
        # Remote plain HTTP is strictly rejected.
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            sb_anywhere.pair("http://seedreflections.com", "sr_live_fake")

        # Home directory cannot be authorized as a folder root.
        with self.assertRaisesRegex(ValueError, "specific AI application"):
            sb_anywhere.local_preview("folder", Path.home())

        # Fail-closed when OS token protection is unavailable.
        with patch.object(sb_anywhere, "_post_integration", return_value=(200, {"integration_id": "i1"})), patch.object(
            sb_anywhere, "protect_token", side_effect=OSError("DPAPI unavailable")
        ):
            paired = sb_anywhere.pair("https://seedreflections.com", "sr_live_secret123")
        self.assertEqual(paired["token_storage"], "environment_required")
        self.assertTrue(paired["environment_required"])
        self.assertNotIn("sr_live_secret123", sb_anywhere._config_path().read_text(encoding="utf-8"))
        with self.assertRaisesRegex(RuntimeError, "SEEDBRIDGE_TOKEN"):
            sb_anywhere.push()

    def test_batched_export_retry_does_not_duplicate_earlier_batches(self) -> None:
        with patch.object(sb_anywhere, "_windows_protect", lambda raw: b"protected:" + raw), patch.object(
            sb_anywhere, "_windows_unprotect", lambda raw: raw.removeprefix(b"protected:")
        ):
            paired = self._invoke("seedbridge", "create-token", "--name", "Batch test", "--provider", "folder", "--pair")
            self.assertEqual(paired.exit_code, 0, paired.output)
            source = self.base / "export"
            source.mkdir()
            (source / "conversations.json").write_text(json.dumps([
                {"id": f"conversation-{i}", "title": f"Conversation {i}", "messages": [
                    {"id": f"message-{i}", "role": "user", "content": f"Question {i}"}
                ]} for i in range(7)
            ]), encoding="utf-8")
            connected = self._invoke("seedbridge", "connect", "folder", str(source), "--authorize")
            self.assertEqual(connected.exit_code, 0, connected.output)
            original = sb_anywhere._post_integration
            calls = 0

            def fail_second_batch(*args, **kwargs):
                nonlocal calls
                if args[1] == "/api/v2/integrations/import":
                    calls += 1
                    if calls == 2:
                        return 503, {"error": "simulated interruption"}
                return original(*args, **kwargs)

            with patch.object(sb_anywhere, "BATCH_CONVERSATIONS", 3), patch.object(
                sb_anywhere, "_post_integration", side_effect=fail_second_batch
            ):
                first = json.loads(self._invoke("seedbridge", "push").output)
            self.assertEqual(first["total_failed"], 1)
            self.assertEqual(len(archive_store.list_conversations()), 3)
            with patch.object(sb_anywhere, "BATCH_CONVERSATIONS", 3):
                second = json.loads(self._invoke("seedbridge", "push").output)
            self.assertEqual(second["total_synced"], 1)
            self.assertEqual(len(archive_store.list_conversations()), 7)
            self.assertEqual(json.loads(self._invoke("seedbridge", "push").output)["total_unchanged"], 1)


if __name__ == "__main__":
    unittest.main()
