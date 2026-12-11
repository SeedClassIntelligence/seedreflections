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
            self.assertEqual(st["version"], "3.3")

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

    def test_knowledge_folders_support_pdf_docx_md_dedup_projects_and_fail_closed_api(self):
        from tests.test_clipper_v2_and_long_docs import _make_text_pdf_bytes

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ProductLibrary"
            (root / "LegalTrigger").mkdir(parents=True)
            (root / "ASG").mkdir(parents=True)
            (root / "THE-SEED-copy").mkdir(parents=True)

            # 1) PDF in LegalTrigger subfolder
            pdf_bytes = _make_text_pdf_bytes(["FCRA Compliance Strategy\nSection 611 dispute verification steps."])
            (root / "LegalTrigger" / "fcra-brief.pdf").write_bytes(pdf_bytes)
            # Identical duplicate PDF in another subfolder -> MUST deduplicate by content hash!
            (root / "THE-SEED-copy" / "fcra-brief-copy.pdf").write_bytes(pdf_bytes)

            # 2) DOCX in ASG subfolder
            docx_buf = io.BytesIO()
            with zipfile.ZipFile(docx_buf, "w") as zf:
                zf.writestr("word/document.xml", '<w:document xmlns:w="x"><w:p><w:r><w:t>ASG Strategic Housing Blueprint and Capital Stack.</w:t></w:r></w:p></w:document>')
            (root / "ASG" / "blueprint.docx").write_bytes(docx_buf.getvalue())

            # 3) Markdown spec + ignored package-lock.json
            (root / "LegalTrigger" / "spec.md").write_text("# LegalTrigger Core Spec\n\nAutomated federal compliance evidence ledger.\n", encoding="utf-8")
            (root / "package-lock.json").write_text('{"name":"ignored","lockfileVersion":3}', encoding="utf-8")

            summary = source_formats.summarize_knowledge_folder(root)
            self.assertEqual(summary["file_count"], 4)
            self.assertEqual(summary["duplicate_file_count"], 1)
            self.assertEqual(summary["unique_file_count"], 3)
            self.assertEqual(summary["file_types"]["pdf"], 2)
            self.assertEqual(summary["file_types"]["docx"], 1)
            self.assertEqual(summary["file_types"]["md"], 1)

            pdf1 = source_formats.conversations_from_file(root / "LegalTrigger" / "fcra-brief.pdf", root, "folder:fld_1")[0]
            pdf2 = source_formats.conversations_from_file(root / "THE-SEED-copy" / "fcra-brief-copy.pdf", root, "folder:fld_1")[0]
            self.assertEqual(pdf1["id"], pdf2["id"])  # exact content-addressed deduplication
            self.assertEqual(pdf1["folder_project"], "LegalTrigger")
            self.assertIn("Section 611", pdf1["messages"][0]["content"])

            docx_rec = source_formats.conversations_from_file(root / "ASG" / "blueprint.docx", root, "folder:fld_1")[0]
            self.assertEqual(docx_rec["folder_project"], "ASG")
            self.assertIn("Capital Stack", docx_rec["messages"][0]["content"])

            # 4) End-to-end Knowledge Folder API control plane (fail-closed!)
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            app = create_app(mode="local", data_dir=data_dir)
            client = TestClient(app)

            pair = client.post("/api/v2/seedbridge/pair/start", json={}).json()
            claimed = client.post("/api/v2/seedbridge/device/claim", json={"code": pair["code"], "name": "Billy-PC"}).json()
            dev_id = claimed["device_id"]
            dev_headers = {"Authorization": f"Bearer {claimed['token']}"}

            # Drive root & bare home directory MUST be rejected (400)
            self.assertEqual(client.post(f"/api/v2/seedbridge/devices/{dev_id}/folders", json={"path": "C:\\"}).status_code, 400)
            self.assertEqual(client.post(f"/api/v2/seedbridge/devices/{dev_id}/folders", json={"path": "C:\\Users\\SEEDN"}).status_code, 400)

            # Valid folder succeeds (201)
            added = client.post(
                f"/api/v2/seedbridge/devices/{dev_id}/folders",
                json={"path": str(root), "project_name": "Product Library", "enabled": True},
            )
            self.assertEqual(added.status_code, 201, added.text)
            folders = added.json()["device"]["custom_folders"]
            self.assertEqual(len(folders), 1)
            fid = folders[0]["id"]

            # Heartbeat returns custom_folders to companion
            rep = client.post("/api/v2/seedbridge/device/report", headers=dev_headers, json={"state": "ready"})
            self.assertEqual(rep.status_code, 200)
            self.assertEqual(rep.json()["custom_folders"][0]["id"], fid)

            # Delivery for enabled folder succeeds (202); unknown folder fails closed (403)
            ok = client.post("/api/v2/seedbridge/device/import", headers=dev_headers, json={"provider": f"folder:{fid}", "conversations": [pdf1, docx_rec]})
            self.assertEqual(ok.status_code, 202, ok.text)
            bad = client.post("/api/v2/seedbridge/device/import", headers=dev_headers, json={"provider": "folder:fld_other", "conversations": [pdf1]})
            self.assertEqual(bad.status_code, 403)

            # Disabling folder immediately blocks further delivery (403)
            tog = client.post(f"/api/v2/seedbridge/devices/{dev_id}/folders/{fid}/toggle", json={"enabled": False})
            self.assertEqual(tog.status_code, 200)
            blocked = client.post("/api/v2/seedbridge/device/import", headers=dev_headers, json={"provider": f"folder:{fid}", "conversations": [pdf1]})
            self.assertEqual(blocked.status_code, 403)

            # Deleting folder removes it cleanly
            rem = client.delete(f"/api/v2/seedbridge/devices/{dev_id}/folders/{fid}")
            self.assertEqual(rem.status_code, 200)
            self.assertEqual(rem.json()["device"]["custom_folders"], [])

    def test_windows_installer_auto_unpacks_when_launched_directly_from_zip_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            app = create_app(mode="local", data_dir=data_dir)
            client = TestClient(app)

            resp = client.get("/api/v2/seedbridge/download?code=srpair_TestCode1234567890abcd")
            self.assertEqual(resp.status_code, 200)
            zf = zipfile.ZipFile(io.BytesIO(resp.content))
            cmd_text = zf.read("Install-SeedBridge.cmd").decode("utf-8")
            self.assertIn('if not exist "seedbridge_client.py"', cmd_text)
            self.assertIn("base64.b64decode", cmd_text)
            self.assertNotIn("Expand-Archive", cmd_text)
            self.assertIn("SR_CODE=srpair_TestCode1234567890abcd", cmd_text)

            if os.name == "nt":
                # Simulate Windows Explorer running ONLY Install-SeedBridge.cmd inside a temp ZIP-preview directory
                # while the real ZIP (with a stub seedbridge_client.py) sits in USERPROFILE\Downloads.
                fake_profile = Path(tmp) / "profile"
                fake_dl = fake_profile / "Downloads"
                fake_localapp = fake_profile / "AppData" / "Local"
                fake_dl.mkdir(parents=True)
                fake_localapp.mkdir(parents=True)
                marker_file = Path(tmp) / "ran_ok.json"
                stub_zip = fake_dl / "seedreflections-seedbridge (2).zip"
                stub_client = (
                    "import json, pathlib, sys\n"
                    f"out = pathlib.Path(r'{marker_file}')\n"
                    "boot = pathlib.Path('pair_bootstrap.json')\n"
                    "out.write_text(json.dumps({'argv': sys.argv[1:], 'has_boot': boot.is_file()}), encoding='utf-8')\n"
                )
                with zipfile.ZipFile(stub_zip, "w") as sz:
                    sz.writestr("seedbridge_client.py", stub_client)
                    sz.writestr("pair_bootstrap.json", json.dumps({"server": "https://seedreflections.com", "code": "srpair_TestCode1234567890abcd"}))
                    sz.writestr("Install-SeedBridge.cmd", cmd_text)

                # Explorer extracts ONLY the .cmd into a GUID_zipname.hex temp dir (without seedbridge_client.py!)
                preview_dir = Path(tmp) / "12087e78-f1fa-4c95-a90a-a1061bc885ae_seedreflections-seedbridge (2).zip.5ae"
                preview_dir.mkdir(parents=True)
                preview_cmd = preview_dir / "Install-SeedBridge.cmd"
                # Remove interactive `timeout /t 4` in test run so it finishes immediately
                preview_cmd.write_text(cmd_text.replace("timeout /t 4 >nul", ""), encoding="utf-8")

                env = os.environ.copy()
                env["USERPROFILE"] = str(fake_profile)
                env["LOCALAPPDATA"] = str(fake_localapp)
                run = subprocess.run(
                    ["cmd.exe", "/c", str(preview_cmd)],
                    cwd=str(preview_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(run.returncode, 0, run.stdout + "\n" + run.stderr)
                self.assertTrue(marker_file.is_file(), f"Installer did not execute unpacked client:\n{run.stdout}\n{run.stderr}")
                info = json.loads(marker_file.read_text(encoding="utf-8"))
                self.assertTrue(info["has_boot"])
                self.assertIn("install", info["argv"])

    def test_re_pairing_requires_matching_installation_id_and_revokes_old_token(self):
        import companion_pairing

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            app = create_app(mode="local", data_dir=data_dir)
            client = TestClient(app)

            # 1. Pair Installation A ("DESKTOP-TEST", installation_id="sbinst_aaaa1111aaaa1111") and authorize providers
            p1 = client.post("/api/v2/seedbridge/pair/start").json()
            c1 = client.post(
                "/api/v2/seedbridge/device/claim",
                json={"code": p1["code"], "name": "DESKTOP-TEST", "platform_os": "Windows", "installation_id": "sbinst_aaaa1111aaaa1111"},
            ).json()
            dev_a, tok_a = c1["device_id"], c1["token"]
            auth = client.post(f"/api/v2/seedbridge/devices/{dev_a}/authorize", json={"providers": ["codex", "exports"]})
            self.assertEqual(auth.status_code, 200)

            # 2. Unrelated Device B with the EXACT SAME computer name but DIFFERENT installation_id:
            #    MUST NOT inherit authorized_providers, MUST NOT revoke dev_a, and BOTH must remain listed!
            p2 = client.post("/api/v2/seedbridge/pair/start").json()
            c2 = client.post(
                "/api/v2/seedbridge/device/claim",
                json={"code": p2["code"], "name": "DESKTOP-TEST", "platform_os": "Windows", "installation_id": "sbinst_bbbb2222bbbb2222"},
            ).json()
            dev_b, tok_b = c2["device_id"], c2["token"]
            self.assertEqual(c2["device"]["authorized_providers"], [])
            # Device A's token MUST still work!
            rep_a_before = client.post("/api/v2/seedbridge/device/report", json={"state": "idle"}, headers={"Authorization": f"Bearer {tok_a}"})
            self.assertEqual(rep_a_before.status_code, 200)

            # 3. Unrelated Device C with the SAME computer name and NO installation_id:
            #    MUST also require fresh authorization (authorized_providers == []) and leave A & B untouched!
            p3 = client.post("/api/v2/seedbridge/pair/start").json()
            c3 = client.post(
                "/api/v2/seedbridge/device/claim",
                json={"code": p3["code"], "name": "DESKTOP-TEST", "platform_os": "Windows"},
            ).json()
            dev_c = c3["device_id"]
            self.assertEqual(c3["device"]["authorized_providers"], [])
            listed_before = client.get("/api/v2/seedbridge/devices").json()["devices"]
            self.assertEqual({d["device_id"] for d in listed_before}, {dev_a, dev_b, dev_c})

            # 4. Genuine re-pair of Installation A (same installation_id="sbinst_aaaa1111aaaa1111"):
            #    MUST inherit ["codex", "exports"], supersede dev_a, AND actually revoke tok_a!
            p4 = client.post("/api/v2/seedbridge/pair/start").json()
            c4 = client.post(
                "/api/v2/seedbridge/device/claim",
                json={"code": p4["code"], "name": "DESKTOP-TEST", "platform_os": "Windows", "installation_id": "sbinst_aaaa1111aaaa1111"},
            ).json()
            dev_a2, tok_a2 = c4["device_id"], c4["token"]
            self.assertNotEqual(dev_a, dev_a2)
            self.assertEqual(sorted(c4["device"]["authorized_providers"]), ["codex", "exports"])

            # Old token tok_a MUST be genuinely revoked (verified both via companion_pairing.verify AND live HTTP 401)!
            self.assertIsNone(companion_pairing.verify(tok_a))
            rep_a_after = client.post("/api/v2/seedbridge/device/report", json={"state": "idle"}, headers={"Authorization": f"Bearer {tok_a}"})
            self.assertEqual(rep_a_after.status_code, 401)
            # New token tok_a2 and unrelated Device B token tok_b MUST still work!
            rep_a2 = client.post("/api/v2/seedbridge/device/report", json={"state": "idle"}, headers={"Authorization": f"Bearer {tok_a2}"})
            self.assertEqual(rep_a2.status_code, 200)
            rep_b = client.post("/api/v2/seedbridge/device/report", json={"state": "idle"}, headers={"Authorization": f"Bearer {tok_b}"})
            self.assertEqual(rep_b.status_code, 200)

            listed_after = client.get("/api/v2/seedbridge/devices").json()["devices"]
            self.assertEqual({d["device_id"] for d in listed_after}, {dev_a2, dev_b, dev_c})

            # 5. Client installation_id persists stably across calls on the same local machine
            cfg_dir = Path(tmp) / "sb_home"
            with patch.object(seedbridge_client, "_config_path", return_value=cfg_dir / "config.json"):
                id1 = seedbridge_client._load_or_create_installation_id()
                id2 = seedbridge_client._load_or_create_installation_id()
                self.assertTrue(id1.startswith("sbinst_"))
                self.assertEqual(id1, id2)

            # Verify exports label explicitly names ChatGPT
            self.assertIn("ChatGPT", source_formats.provider_catalog()["exports"]["name"])

    def test_standalone_mbox_file_imports_directly_through_seedbridge(self):
        import archive_store
        import connector_store

        sample_mbox = (
            "From sender@example.com Wed Dec  9 12:00:00 2026\r\n"
            "From: Founder <sender@example.com>\r\n"
            "To: team@example.com\r\n"
            "Subject: SCIA Architecture Review Notes\r\n"
            "Date: Wed, 09 Dec 2026 12:00:00 +0000\r\n"
            "X-Gmail-Labels: Inbox,Important\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            "\r\n"
            "Please keep standalone Gmail .mbox exports working cleanly through SeedBridge.\r\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports_dir = root / "Downloads"
            exports_dir.mkdir(parents=True)
            mbox_path = exports_dir / "All mail Including Spam and Trash.mbox"
            mbox_path.write_bytes(sample_mbox.encode("utf-8"))

            # 1. Direct parser check via iter_conversations_from_file
            direct = list(source_formats.iter_conversations_from_file(mbox_path, exports_dir, "exports"))
            self.assertEqual(len(direct), 1)
            self.assertEqual(direct[0]["source_platform"], "gmail")
            self.assertIn("SCIA Architecture Review Notes", direct[0]["title"])

            # 2. Full SeedBridge/connector sync check
            orig_arch_db = archive_store.DB_PATH
            orig_conn_db = connector_store.DB_PATH
            db_file = root / "archive.db"
            archive_store.DB_PATH = db_file
            connector_store.DB_PATH = db_file
            try:
                archive_store.initialize()
                conn = connector_store.add_connector("exports", str(exports_dir))
                sync = connector_store.sync_connector(conn["id"])
                self.assertEqual(sync["status"], "synced")
                self.assertEqual(sync["files_changed"], 1)
                self.assertEqual(sync["conversations"], 1)
                self.assertEqual(sync["errors"], [])
                stored = archive_store.list_conversations(limit=10)
                self.assertEqual(len(stored), 1)
                self.assertIn("SCIA Architecture Review Notes", stored[0]["title"])
            finally:
                archive_store.DB_PATH = orig_arch_db
                connector_store.DB_PATH = orig_conn_db


if __name__ == "__main__":
    unittest.main()
