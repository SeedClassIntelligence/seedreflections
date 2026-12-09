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
                self.assertIn("seedbridge_client.py", names)
                self.assertIn("source_formats.py", names)
                self.assertIn("Install-SeedBridge.cmd", names)
                self.assertIn("Run-SeedBridge.bat", names)
                self.assertIn("install-seedbridge.sh", names)
                self.assertIn("README.txt", names)
                zf.extractall(extract_dir)

            # Execute the unpacked standalone script from an isolated directory with NO repo on PYTHONPATH!
            pkg_dir = extract_dir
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
            self.assertEqual(st["version"], "3.2")

    def test_tokenless_pairing_opt_in_consent_pause_and_disconnect_control_plane(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            app = create_app(mode="local", data_dir=data_dir)
            client = TestClient(app)

            # 1) Start short-lived browser pairing (zero API key displayed)
            started = client.post("/api/v2/seedbridge/pair/start", json={})
            self.assertEqual(started.status_code, 201, started.text)
            pair_data = started.json()
            self.assertTrue(pair_data["code"].startswith("srpair_"))
            self.assertTrue(pair_data["protocol_url"].startswith("seedbridge://pair?"))
            self.assertIn(pair_data["code"], pair_data["installer_url"])

            # Verify installer embeds pair_bootstrap.json with short-lived code (no sr_live_ key)
            zip_resp = client.get(pair_data["installer_url"])
            self.assertEqual(zip_resp.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
                boot = json.loads(zf.read("pair_bootstrap.json").decode("utf-8"))
                self.assertEqual(boot["code"], pair_data["code"])

            # 2) Companion claims single-use code once; second claim must fail
            claimed = client.post(
                "/api/v2/seedbridge/device/claim",
                json={"code": pair_data["code"], "name": "Billy-Desktop", "platform_os": "Windows 11"},
            )
            self.assertEqual(claimed.status_code, 201, claimed.text)
            dev_id = claimed.json()["device_id"]
            dev_token = claimed.json()["token"]
            self.assertTrue(dev_token.startswith("srdevice_"))
            self.assertEqual(claimed.json()["device"]["authorized_providers"], [])

            reused = client.post(
                "/api/v2/seedbridge/device/claim",
                json={"code": pair_data["code"], "name": "ReuseAttempt"},
            )
            self.assertEqual(reused.status_code, 400)

            dev_headers = {"Authorization": f"Bearer {dev_token}"}

            # 3) Companion reports discovered platforms; user sees them inside SeedReflections
            rep = client.post(
                "/api/v2/seedbridge/device/report",
                headers=dev_headers,
                json={
                    "state": "ready",
                    "discovered": [
                        {"provider": "antigravity", "name": "Antigravity", "conversation_count": 12, "message_count": 200},
                        {"provider": "exports", "name": "AI Exports (Downloads)", "conversation_count": 50, "message_count": 800},
                    ],
                    "rescan_completed": True,
                },
            )
            self.assertEqual(rep.status_code, 200, rep.text)
            self.assertEqual(rep.json()["authorized_providers"], [])

            # 4) Fail-closed consent: importing BEFORE authorization must be 403 Forbidden
            sample_conv = [{"id": "ag-test-1", "title": "Consent test", "messages": [{"role": "user", "content": "hi"}]}]
            denied = client.post(
                "/api/v2/seedbridge/device/import",
                headers=dev_headers,
                json={"provider": "antigravity", "conversations": sample_conv},
            )
            self.assertEqual(denied.status_code, 403)

            # 5) User explicitly authorizes ONLY antigravity (Downloads stays unchecked & blocked!)
            auth_resp = client.post(
                f"/api/v2/seedbridge/devices/{dev_id}/authorize",
                json={"providers": ["antigravity"]},
            )
            self.assertEqual(auth_resp.status_code, 200, auth_resp.text)
            self.assertEqual(auth_resp.json()["device"]["authorized_providers"], ["antigravity"])

            # Antigravity succeeds (202), Downloads/exports still blocked (403)
            ok_imp = client.post(
                "/api/v2/seedbridge/device/import",
                headers=dev_headers,
                json={"provider": "antigravity", "conversations": sample_conv},
            )
            self.assertEqual(ok_imp.status_code, 202, ok_imp.text)
            still_denied = client.post(
                "/api/v2/seedbridge/device/import",
                headers=dev_headers,
                json={"provider": "exports", "conversations": sample_conv},
            )
            self.assertEqual(still_denied.status_code, 403)

            # 6) Pause blocks imports (409), Resume re-enables (202)
            p_resp = client.post(f"/api/v2/seedbridge/devices/{dev_id}/control", json={"action": "pause"})
            self.assertEqual(p_resp.status_code, 200)
            paused_imp = client.post(
                "/api/v2/seedbridge/device/import",
                headers=dev_headers,
                json={"provider": "antigravity", "conversations": sample_conv},
            )
            self.assertEqual(paused_imp.status_code, 409)

            r_resp = client.post(f"/api/v2/seedbridge/devices/{dev_id}/control", json={"action": "resume"})
            self.assertEqual(r_resp.status_code, 200)

            # 7) Disconnect revokes device token immediately (401 on subsequent report/import)
            d_resp = client.post(f"/api/v2/seedbridge/devices/{dev_id}/control", json={"action": "disconnect"})
            self.assertEqual(d_resp.status_code, 200)
            after_disc = client.post("/api/v2/seedbridge/device/report", headers=dev_headers, json={"state": "idle"})
            self.assertEqual(after_disc.status_code, 401)

    def test_exports_scanner_detects_printed_ai_pdfs_and_captured_markdown_only(self):
        from tests.test_clipper_v2_and_long_docs import _make_text_pdf_bytes

        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp) / "Downloads"
            dl.mkdir(parents=True)

            # 1) Printed ChatGPT PDF (like MIKH.pdf) -> MUST be detected & parsed as chatgpt
            cgpt_pdf = dl / "MIKH.pdf"
            cgpt_pdf.write_bytes(_make_text_pdf_bytes([
                "Take your curiosity further\nScan to get the ChatGPT app",
                "2 / 3\nMIKH\nYou\nWhat does OBI represent?\nTake your curiosity further\nScan to get the ChatGPT app",
                "3 / 3\nChatGPT\nOBI is the Ontology for Biomedical Investigations.\nTake your curiosity further\nScan to get the ChatGPT app",
            ]))

            # 2) Captured AI Markdown from SeedReflections Capture -> MUST be detected & parsed as chatgpt
            cgpt_md = dl / "mikh-capture.md"
            cgpt_md.write_text(
                "# MIKH\n\n"
                "- **Source:** ChatGPT (https://chatgpt.com/c/6aaf4c35-9348-83e8-ad82-5c1c5b7265fe)\n"
                "- **Messages:** 2 (14 words)\n\n"
                "---\n\n## You\n\nExplain ACES RM lenses.\n\n"
                "---\n\n## ChatGPT\n\nEach lens performs an investigative operation.\n",
                encoding="utf-8",
            )

            # 3) Unrelated non-AI PDF & non-AI Markdown -> MUST be ignored (0 false positives)
            other_pdf = dl / "Bylaws-Companion.pdf"
            other_pdf.write_bytes(_make_text_pdf_bytes([
                "Corporate Bylaws Companion\nArticle I: Name and Purpose\nSection 1.1 Registered Office.",
            ]))
            other_md = dl / "README.md"
            other_md.write_text("# My Project\n\nRun `npm install` to get started.\n", encoding="utf-8")

            found_files = source_formats.candidate_conversation_files(dl, "exports")
            found_names = sorted(p.name for p in found_files)
            self.assertEqual(found_names, ["MIKH.pdf", "mikh-capture.md"])

            pdf_convs = source_formats.conversations_from_file(cgpt_pdf, dl, "exports")
            self.assertEqual(len(pdf_convs), 1)
            self.assertEqual(pdf_convs[0]["source_platform"], "chatgpt")
            self.assertEqual(pdf_convs[0]["title"], "MIKH")
            pdf_body = "\n".join(m["content"] for m in pdf_convs[0]["messages"])
            self.assertIn("Ontology for Biomedical Investigations", pdf_body)
            self.assertNotIn("Take your curiosity further", pdf_body)

            md_convs = source_formats.conversations_from_file(cgpt_md, dl, "exports")
            self.assertEqual(len(md_convs), 1)
            self.assertEqual(md_convs[0]["source_platform"], "chatgpt")
            self.assertEqual(md_convs[0]["id"], "md-chatgpt-6aaf4c35-9348-83e8-ad82-5c1c5b7265fe")
            self.assertEqual(len(md_convs[0]["messages"]), 2)
            self.assertEqual([m["role"] for m in md_convs[0]["messages"]], ["user", "assistant"])


if __name__ == "__main__":
    unittest.main()
