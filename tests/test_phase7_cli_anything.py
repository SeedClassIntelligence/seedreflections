"""Phase 7 tests: CLI-Anything compliant `seedreflections` CLI, --json contract, REPL, and stateful session."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from click.testing import CliRunner
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "cli"))
sys.path.insert(0, os.path.dirname(__file__))

import archive_store
import secret_store
from cli_anything.seedreflections.core.session import CLISession
from cli_anything.seedreflections.seedreflections_cli import cli
from cli_anything.seedreflections.utils.repl_skin import ReplSkin
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall
from support import remove_temp


class _StubCLIGateway(ModelGatewayV2):
    def __init__(self):
        super().__init__(monthly_budget_usd=50.0)
        self.calls = 0

    def stream_chat(self, route, messages, tools=None, *, caller="workspace_stream"):
        self.calls += 1
        if self.calls == 1:
            yield GatewayEvent(
                kind="tool_call",
                tool_call=ToolCall(
                    id="cli-tc-1",
                    name="draft_artifact",
                    arguments={
                        "kind": "plan",
                        "title": "CLI Drafted Roadmap",
                        "content_md": "# CLI Roadmap\n\n- Shipped via cli-anything-seedreflections.\n",
                    },
                ),
            )
            yield GatewayEvent(kind="done", prompt_tokens=90, completion_tokens=20, cost_usd=0.0)
            return
        yield GatewayEvent(kind="delta", text="Created **CLI Drafted Roadmap** from your attached note.")
        yield GatewayEvent(kind="done", prompt_tokens=110, completion_tokens=18, cost_usd=0.0)


class CLIAnythingSeedReflectionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.session_file = self.root / "cli_session.json"
        isolated_db = self.root / "legacy_archive.db"
        # Isolate both SeedBridge Anywhere credentials AND server secret_store/archive_store
        # from host Windows DPAPI credentials and the repo's local data/archive.db.
        self._patches = [
            patch.dict(os.environ, {"SEEDBRIDGE_HOME": str(self.root / "seedbridge_home")}, clear=False),
            patch.object(archive_store, "DB_PATH", isolated_db),
            patch.object(secret_store, "DB_PATH", isolated_db),
        ]
        for p in self._patches:
            p.start()
        self.gateway = _StubCLIGateway()
        self.app = create_app(
            mode="local",
            data_dir=self.root / "data",
            gateway=self.gateway,
            companion_enabled=True,
            legacy_platform_enabled=True,
            legacy_data_bridge=False,
        )
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8476")
        self.client.__enter__()
        self.runner = CliRunner()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for p in reversed(self._patches):
            p.stop()
        remove_temp(self.temp)

    def _invoke(self, args: list[str], *, input_text: str | None = None):
        base_args = ["--server", "http://127.0.0.1:8476", "--session-file", str(self.session_file)]
        return self.runner.invoke(
            cli,
            base_args + args,
            input=input_text,
            obj=SimpleNamespace(_test_transport=self.client._transport),
            catch_exceptions=False,
        )

    def test_stateful_session_undo_redo_and_token_redaction(self):
        sess = CLISession(path=self.session_file)
        pub = sess.mutate(server_url="https://seedreflections.com", token="TOP_SECRET_BEARER")
        self.assertNotIn("TOP_SECRET_BEARER", json.dumps(pub))
        self.assertTrue(pub["authenticated_token_configured"])

        sess.attach_conversation("conv-1")
        sess.attach_conversation("conv-2")
        self.assertEqual(sess.state["attached_conversation_ids"], ["conv-1", "conv-2"])

        ok, after_undo = sess.undo()
        self.assertTrue(ok)
        self.assertEqual(after_undo["attached_conversation_ids"], ["conv-1"])

        ok, after_redo = sess.redo()
        self.assertTrue(ok)
        self.assertEqual(after_redo["attached_conversation_ids"], ["conv-1", "conv-2"])

        # Re-loading from disk preserves state and undo history
        reloaded = CLISession(path=self.session_file)
        self.assertEqual(reloaded.state["server_url"], "https://seedreflections.com")
        self.assertEqual(reloaded.state["attached_conversation_ids"], ["conv-1", "conv-2"])

    def test_skill_file_packaged_and_discoverable_by_repl_skin(self):
        skin = ReplSkin("seedreflections", version="2.0.0")
        skill = skin.skill_path()
        self.assertIsNotNone(skill)
        assert skill is not None
        text = skill.read_text(encoding="utf-8")
        self.assertIn("cli-anything-seedreflections", text)
        self.assertIn("seedreflections --json", text)

    def test_end_to_end_json_commands_archive_artifacts_work_and_repl(self):
        # 1. Status, models, runners, SeedBridge discovery
        st = self._invoke(["--json", "status"])
        self.assertEqual(st.exit_code, 0, st.output)
        st_data = json.loads(st.output)
        self.assertEqual(st_data["health"]["status"], "healthy")
        self.assertTrue(st_data["capabilities"]["streaming_sse"])

        mods = self._invoke(["--json", "models"])
        self.assertEqual(mods.exit_code, 0, mods.output)
        mods_data = json.loads(mods.output)
        self.assertEqual(mods_data["platform_ai"]["label"], "Use SeedReflections AI")
        self.assertEqual(mods_data["own_key"]["label"], "Use my own model account")

        runners = self._invoke(["--json", "companion", "runners"])
        self.assertEqual(runners.exit_code, 0, runners.output)
        runner_ids = {r["id"] for r in json.loads(runners.output)["runners"]}
        self.assertTrue({"builtin", "opencode", "goose"}.issubset(runner_ids))

        sb = self._invoke(["--json", "seedbridge", "discover"])
        self.assertEqual(sb.exit_code, 0, sb.output)
        self.assertIn("discovered", json.loads(sb.output))

        # 2. Import JSON conversation export, wait for worker, search & show
        export_file = self.root / "export.json"
        export_file.write_text(
            json.dumps(
                [
                    {
                        "id": "cli-conv-1",
                        "title": "CLI Anything Architecture",
                        "create_time": 1730000000,
                        "mapping": {
                            "n1": {
                                "message": {
                                    "author": {"role": "user"},
                                    "content": {"parts": ["We want SeedReflections to expose a clean CLI with --json output."]},
                                }
                            },
                            "n2": {
                                "message": {
                                    "author": {"role": "assistant"},
                                    "content": {"parts": ["Agreed. Wrap scia_api with Click, --json, REPL, and SKILL.md."]},
                                }
                            },
                        },
                    }
                ]
            ),
            encoding="utf-8",
        )
        imp = self._invoke(["--json", "archive", "import", str(export_file)])
        self.assertEqual(imp.exit_code, 0, imp.output)

        # Wait briefly for async import job to index the conversation
        cid = None
        for _ in range(25):
            listed = self._invoke(["--json", "archive", "search", "SKILL.md"])
            convs = json.loads(listed.output).get("conversations") or []
            if convs:
                cid = convs[0].get("id") or convs[0].get("conversation_id")
                break
            time.sleep(0.1)
        self.assertIsNotNone(cid, "Imported conversation should appear in archive search")

        shown = self._invoke(["--json", "archive", "show", cid])
        self.assertEqual(shown.exit_code, 0, shown.output)
        self.assertGreaterEqual(len(json.loads(shown.output)["messages"]), 2)

        # 3. Durable Artifact create -> show -> update -> export to disk
        created = self._invoke(
            ["--json", "artifact", "create", "--kind", "plan", "--title", "CLI Launch Plan", "--content", "# V1\nInitial."]
        )
        self.assertEqual(created.exit_code, 0, created.output)
        aid = json.loads(created.output)["artifact"]["artifact_id"]

        updated = self._invoke(
            ["--json", "artifact", "update", aid, "--title", "CLI Launch Plan", "--content", "# V2\nUpdated."]
        )
        self.assertEqual(updated.exit_code, 0, updated.output)
        self.assertEqual(json.loads(updated.output)["artifact"]["current_version"], 2)

        out_md = self.root / "exported.md"
        exported = self._invoke(["--json", "artifact", "export", aid, "--out", str(out_md)])
        self.assertEqual(exported.exit_code, 0, exported.output)
        self.assertIn("# V2", out_md.read_text(encoding="utf-8"))

        # 4. Streaming Work Studio `work ask --json` with attached file + conversation
        note_file = self.root / "idea.md"
        note_file.write_text("# Idea\nBuild agent-native SeedReflections CLI.\n", encoding="utf-8")
        asked = self._invoke(
            ["--json", "work", "ask", "Draft our CLI roadmap", "--attach", cid, "--file", str(note_file)]
        )
        self.assertEqual(asked.exit_code, 0, asked.output)
        ask_data = json.loads(asked.output)
        self.assertIn("CLI Drafted Roadmap", ask_data["answer"])
        self.assertEqual(len(ask_data["drafts"]), 1)
        self.assertIsNotNone(ask_data["session_id"])

        # 5. Interactive REPL starts cleanly, prints help, and exits cleanly
        repl_res = self._invoke(["repl"], input_text="help\nexit\n")
        self.assertEqual(repl_res.exit_code, 0, repl_res.output)
        self.assertIn("SeedReflections CLI", repl_res.output)
        self.assertIn("Goodbye from SeedReflections", repl_res.output)


if __name__ == "__main__":
    unittest.main()
