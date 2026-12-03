"""Tests for Cross-AI Idea Continuity (clusters, timeout handoffs, compare, confirm, Workspace tool & CLI)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from click.testing import CliRunner
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CLI_ROOT = ROOT / "cli"
if str(CLI_ROOT) not in sys.path:
    sys.path.insert(0, str(CLI_ROOT))

from cli_anything.seedreflections.seedreflections_cli import cli
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall


class IdeaContinuityTests(unittest.TestCase):
    def _seed_cross_platform_archive(self, app) -> dict[str, str]:
        repo = app.state.runtime.repo
        # 1. ChatGPT thread (10:00Z)
        r1 = repo.import_conversations(
            "local",
            [
                {
                    "id": "conv-chatgpt-sync",
                    "title": "SeedBridge local desktop sync architecture",
                    "platform": "chatgpt",
                    "updated_at": "2026-12-01T10:00:00+00:00",
                    "messages": [
                        {
                            "ordinal": 0,
                            "role": "user",
                            "content": "Design SeedBridge local desktop sync for Codex and Claude folders with SHA-256 deduplication and explicit user consent.",
                        },
                        {
                            "ordinal": 1,
                            "role": "assistant",
                            "content": "I recommend a lightweight desktop CLI daemon that hashes files with SHA-256 and pushes changed JSONL transcripts over HTTPS. Keep folder access strictly read-only so user history is never altered.",
                        },
                    ],
                }
            ],
            filename="chatgpt.json",
            platform="chatgpt",
        )
        # 2. Claude thread (11:30Z — 1.5h later after hitting ChatGPT timeout!)
        r2 = repo.import_conversations(
            "local",
            [
                {
                    "id": "conv-claude-sync",
                    "title": "Continuing SeedBridge desktop sync security review",
                    "platform": "claude",
                    "updated_at": "2026-12-01T11:30:00+00:00",
                    "messages": [
                        {
                            "ordinal": 0,
                            "role": "user",
                            "content": "I hit a timeout earlier. Let us review SeedBridge desktop sync security, SHA-256 deduplication, and token encryption on Windows.",
                        },
                        {
                            "ordinal": 1,
                            "role": "assistant",
                            "content": "However, avoid storing scoped API tokens in plaintext JSON files on Windows. Use Windows DPAPI protection and reject symlinks escaping the authorized folder root before hashing JSONL transcripts.",
                        },
                    ],
                }
            ],
            filename="claude.json",
            platform="claude",
        )
        # 3. Gemini thread (14:00Z — 2.5h later)
        r3 = repo.import_conversations(
            "local",
            [
                {
                    "id": "conv-gemini-sync",
                    "title": "SeedBridge desktop sync live SSE workspace refresh",
                    "platform": "gemini",
                    "updated_at": "2026-12-01T14:00:00+00:00",
                    "messages": [
                        {
                            "ordinal": 0,
                            "role": "user",
                            "content": "When SeedBridge desktop sync pushes updated JSONL transcripts via SHA-256 deduplication, how should the live Workspace refresh?",
                        },
                        {
                            "ordinal": 1,
                            "role": "assistant",
                            "content": "I suggest publishing an archive.updated Server-Sent Event on WorkspaceEventBus immediately after import succeeds so open tabs refresh live without polling.",
                        },
                    ],
                }
            ],
            filename="gemini.json",
            platform="gemini",
        )
        # 4. Completely unrelated conversation (must NOT cluster with SeedBridge!)
        r4 = repo.import_conversations(
            "local",
            [
                {
                    "id": "conv-unrelated-pasta",
                    "title": "Sourdough focaccia baking hydration schedule",
                    "platform": "chatgpt",
                    "updated_at": "2026-12-01T15:00:00+00:00",
                    "messages": [
                        {"ordinal": 0, "role": "user", "content": "Give me a rosemary olive oil focaccia recipe with 80 percent hydration."},
                        {"ordinal": 1, "role": "assistant", "content": "Mix bread flour, warm water, sea salt, active sourdough starter, and cold ferment overnight."},
                    ],
                }
            ],
            filename="pasta.json",
            platform="chatgpt",
        )
        return {
            "chatgpt": r1["conversation_ids"][0],
            "claude": r2["conversation_ids"][0],
            "gemini": r3["conversation_ids"][0],
            "unrelated": r4["conversation_ids"][0],
        }

    def test_cross_platform_clustering_handoffs_compare_confirm_tool_and_cli(self) -> None:
        step_counter = {"n": 0}

        def fake_transport(route, messages, tools):
            if tools and step_counter["n"] == 0:
                step_counter["n"] += 1
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(id="tc1", name="correlate_across_platforms", arguments={"cross_platform_only": True}),
                )
                yield GatewayEvent(kind="done", prompt_tokens=80, completion_tokens=20)
                return
            yield GatewayEvent(
                kind="delta",
                text="## Consistent Core\nChatGPT, Claude, and Gemini converged on read-only SHA-256 SeedBridge sync while adding DPAPI security and live SSE.",
            )
            yield GatewayEvent(kind="done", prompt_tokens=150, completion_tokens=45)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            gw = ModelGatewayV2(transport_fn=fake_transport)
            app = create_app(mode="local", data_dir=base / "data", gateway=gw, legacy_platform_enabled=False)
            ids = self._seed_cross_platform_archive(app)
            client = TestClient(app, base_url="http://127.0.0.1:18478")
            try:
                # 1. Discover cross-platform clusters
                resp = client.get("/api/v2/continuity/clusters", params={"cross_platform_only": "true"})
                self.assertEqual(resp.status_code, 200, resp.text)
                data = resp.json()
                self.assertEqual(data["cross_platform_clusters"], 1)
                cluster = data["clusters"][0]
                self.assertTrue(cluster["cross_platform"])
                self.assertEqual(set(cluster["platforms"]), {"chatgpt", "claude", "gemini"})
                self.assertNotIn(ids["unrelated"], cluster["conversation_ids"])
                self.assertGreaterEqual(len(cluster["handoffs"]), 2)
                self.assertEqual(cluster["handoffs"][0]["from_platform"], "ChatGPT")
                self.assertEqual(cluster["handoffs"][0]["to_platform"], "Claude")
                self.assertEqual(cluster["handoffs"][0]["gap_hours"], 1.5)
                # Ensure verbatim excerpts + caveats extracted cleanly
                claude_persp = next(p for p in cluster["perspectives"] if p["platform"] == "claude")
                self.assertTrue(any("DPAPI" in c["excerpt"] or "plaintext" in c["excerpt"] for c in claude_persp["cautions"]))

                # 2. Governed comparison (deterministic + AI synthesis)
                cmp_resp = client.post(
                    "/api/v2/continuity/compare",
                    json={
                        "conversation_ids": [ids["chatgpt"], ids["claude"], ids["gemini"]],
                        "topic": "SeedBridge Sync",
                        "synthesize": True,
                        "provider": "ollama",
                        "model": "qwen2.5:7b",
                    },
                )
                self.assertEqual(cmp_resp.status_code, 200, cmp_resp.text)
                cmp_json = cmp_resp.json()
                self.assertTrue(cmp_json["ai_synthesized"])
                self.assertIn("Consistent Core", cmp_json["synthesis_md"])

                # 3. Human confirm promotes to a durable Recovered Seed artifact with 3-platform evidence
                conf_resp = client.post(
                    "/api/v2/continuity/confirm",
                    json={
                        "title": "Recovered Seed: SeedBridge Desktop Sync",
                        "conversation_ids": [ids["chatgpt"], ids["claude"], ids["gemini"]],
                        "kind": "brief",
                    },
                )
                self.assertEqual(conf_resp.status_code, 201, conf_resp.text)
                conf_json = conf_resp.json()
                self.assertTrue(conf_json["confirmed"])
                self.assertEqual(conf_json["evidence_count"], 3)
                self.assertEqual(set(conf_json["platforms"]), {"ChatGPT", "Claude", "Gemini"})

                # 4. Native Workspace tool `correlate_across_platforms` executes and cites sources
                step_counter["n"] = 0
                ws_resp = client.post(
                    "/api/v2/work/stream",
                    json={
                        "prompt": "Compare what ChatGPT, Claude, and Gemini said about SeedBridge sync",
                        "provider": "ollama",
                        "model": "qwen2.5:7b",
                    },
                )
                self.assertEqual(ws_resp.status_code, 200)
                self.assertIn("correlate_across_platforms", ws_resp.text)
                self.assertIn("Consistent Core", ws_resp.text)

                # 5. CLI `continuity clusters` & `continuity confirm`
                runner = CliRunner()
                sess_file = base / "cli_sess.json"
                cli_clusters = runner.invoke(
                    cli,
                    ["--json", "--server", "http://127.0.0.1:18478", "--session-file", str(sess_file), "continuity", "clusters", "--cross-platform"],
                    obj=SimpleNamespace(_test_transport=client._transport),
                    catch_exceptions=False,
                )
                self.assertEqual(cli_clusters.exit_code, 0, cli_clusters.output)
                self.assertEqual(json.loads(cli_clusters.output)["cross_platform_clusters"], 1)

                cli_confirm = runner.invoke(
                    cli,
                    [
                        "--json", "--server", "http://127.0.0.1:18478", "--session-file", str(sess_file),
                        "continuity", "confirm",
                        "--title", "CLI Recovered Seed",
                        "--conv", ids["chatgpt"],
                        "--conv", ids["claude"],
                    ],
                    obj=SimpleNamespace(_test_transport=client._transport),
                    catch_exceptions=False,
                )
                self.assertEqual(cli_confirm.exit_code, 0, cli_confirm.output)
                self.assertTrue(json.loads(cli_confirm.output)["confirmed"])
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
