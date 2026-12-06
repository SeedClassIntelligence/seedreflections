"""End-to-end tests for SeedBridge v2.0 auto-discovery (Antigravity, Codex, Downloads AI exports),
connect_all(), and the standalone /api/v2/seedbridge/download ZIP package.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import seedbridge_client
from cli.cli_anything.seedreflections.core import source_formats
from scia_api.app import create_app


class SeedBridgeAutoDiscoveryTests(unittest.TestCase):
    def test_scan_discovers_antigravity_codex_and_downloads_ai_exports_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_home.mkdir()

            # 1) Antigravity conversation (transcript.jsonl + transcript_full.jsonl that must be skipped)
            ag_logs = fake_home / ".gemini" / "antigravity" / "brain" / "conv-1234-abcd" / ".system_generated" / "logs"
            ag_logs.mkdir(parents=True)
            (ag_logs / "transcript.jsonl").write_text(
                "\n".join([
                    json.dumps({
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "created_at": "2026-12-06T10:00:00Z",
                        "content": "<USER_REQUEST>\nBuild automated SeedBridge discovery.\n</USER_REQUEST>\n<ADDITIONAL_METADATA>ignore</ADDITIONAL_METADATA>",
                    }),
                    json.dumps({
                        "step_index": 1,
                        "type": "GENERIC",
                        "content": "tool stdout noise that should not become a chat turn",
                    }),
                    json.dumps({
                        "step_index": 2,
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-06T10:00:05Z",
                        "content": "Automated SeedBridge discovery is ready.",
                    }),
                ]),
                encoding="utf-8",
            )
            (ag_logs / "transcript_full.jsonl").write_text('{"type":"USER_INPUT","content":"dup"}\n', encoding="utf-8")

            # 2) Codex session
            codex_dir = fake_home / ".codex" / "sessions"
            codex_dir.mkdir(parents=True)
            (codex_dir / "session1.jsonl").write_text(
                "\n".join([
                    json.dumps({"session_id": "cx-1", "role": "user", "content": "Review harness architecture"}),
                    json.dumps({"session_id": "cx-1", "role": "assistant", "content": "Architecture reviewed."}),
                ]),
                encoding="utf-8",
            )

            # 3) Downloads with 1 real ChatGPT export ZIP + 2 unrelated non-AI files that MUST be ignored
            dl_dir = fake_home / "Downloads"
            dl_dir.mkdir(parents=True)
            chatgpt_export = [
                {
                    "id": "gpt-exp-1",
                    "title": "Harness Research",
                    "mapping": {
                        "n1": {"message": {"author": {"role": "user"}, "content": {"parts": ["Explain harness contracts."]}}},
                        "n2": {"message": {"author": {"role": "assistant"}, "content": {"parts": ["A contract defines promises."]}}},
                    },
                }
            ]
            with zipfile.ZipFile(dl_dir / "chatgpt-export.zip", "w") as zf:
                zf.writestr("conversations.json", json.dumps(chatgpt_export))
            (dl_dir / "random-config.json").write_text(json.dumps({"theme": "dark", "version": 2}), encoding="utf-8")
            with zipfile.ZipFile(dl_dir / "photos.zip", "w") as zf:
                zf.writestr("vacation.txt", "not an ai export")

            bridge_dir = Path(tmp) / "bridge"
            with patch.object(Path, "home", return_value=fake_home), patch.dict(
                os.environ,
                {
                    "SEEDBRIDGE_HOME": str(bridge_dir),
                    "CODEX_HOME": str(fake_home / ".codex"),
                    "CLAUDE_CONFIG_DIR": str(fake_home / ".claude"),
                },
                clear=False,
            ):
                report = seedbridge_client.scan()
                by_provider = {p["provider"]: p for p in report["platforms"]}

                self.assertTrue(by_provider["antigravity"]["detected"])
                self.assertEqual(by_provider["antigravity"]["file_count"], 1)
                self.assertEqual(by_provider["antigravity"]["conversation_count"], 1)
                self.assertEqual(by_provider["antigravity"]["message_count"], 2)

                self.assertTrue(by_provider["codex"]["detected"])
                self.assertEqual(by_provider["codex"]["conversation_count"], 1)

                self.assertTrue(by_provider["exports"]["detected"])
                self.assertEqual(by_provider["exports"]["file_count"], 1)
                self.assertEqual(by_provider["exports"]["conversation_count"], 1)

                # Verify Antigravity USER_REQUEST unwrapping cleanly stripped metadata wrappers
                ag_conv = list(
                    source_formats.iter_conversations_from_file(
                        ag_logs / "transcript.jsonl",
                        fake_home / ".gemini" / "antigravity" / "brain",
                        "antigravity",
                    )
                )[0]
                self.assertEqual(ag_conv["messages"][0]["content"], "Build automated SeedBridge discovery.")
                self.assertEqual(ag_conv["messages"][1]["content"], "Automated SeedBridge discovery is ready.")

                # Verify connect_all requires authorization first, then connects all detected platforms in one call
                unauth = seedbridge_client.connect_all(authorize=False)
                self.assertFalse(unauth["connected"])
                self.assertTrue(unauth["authorization_required"])
                self.assertGreaterEqual(len(unauth["targets"]), 3)

                # Simulate paired config and authorize all detected sources
                seedbridge_client._atomic_json(
                    seedbridge_client._config_path(),
                    {"server": "https://seedreflections.com", "token": "file:c3JfbGl2ZV90ZXN0", "sources": []},
                )
                connected = seedbridge_client.connect_all(["antigravity", "codex", "exports"], authorize=True)
                self.assertTrue(connected["connected"])
                self.assertEqual(connected["connected_count"], 3)

    def test_seedbridge_download_zip_is_valid_and_runs_standalone(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            app = create_app(mode="local", data_dir=data_dir)
            client = TestClient(app)

            resp = client.get("/api/v2/seedbridge/download")
            self.assertEqual(resp.status_code, 200, resp.text)
            self.assertIn("application/zip", resp.headers.get("content-type", ""))

            extract_dir = Path(tmp) / "unpacked"
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                names = set(zf.namelist())
                self.assertIn("seedreflections-seedbridge/seedbridge_client.py", names)
                self.assertIn("seedreflections-seedbridge/source_formats.py", names)
                self.assertIn("seedreflections-seedbridge/Run-SeedBridge.bat", names)
                self.assertIn("seedreflections-seedbridge/run-seedbridge.sh", names)
                self.assertIn("seedreflections-seedbridge/README.txt", names)
                zf.extractall(extract_dir)

            # Execute the unpacked standalone script from an isolated directory with NO repo on PYTHONPATH!
            pkg_dir = extract_dir / "seedreflections-seedbridge"
            env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
            env["SEEDBRIDGE_HOME"] = str(Path(tmp) / "isolated-home")
            run = subprocess.run(
                [sys.executable, str(pkg_dir / "seedbridge_client.py"), "status"],
                cwd=str(pkg_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            st = json.loads(run.stdout)
            self.assertEqual(st["name"], "SeedBridge")
            self.assertEqual(st["version"], "2.0")


if __name__ == "__main__":
    unittest.main()
