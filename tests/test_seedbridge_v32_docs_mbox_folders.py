"""Tests for SeedBridge v3.2:
- Antigravity Docs & Blueprints (.md artifacts in ~/.gemini/antigravity/brain)
- Streaming Google Takeout Mail (.mbox inside ZIPs — skipping Spam/Trash and binary attachments)
- Local Work Folders & Cloned GitHub Repo Docs (.md, .txt, .csv, .rst — skipping node_modules/.git/dist)
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import seedbridge_client
from cli.cli_anything.seedreflections.core import source_formats


class SeedBridgeV32DocsMboxFolderTests(unittest.TestCase):
    def test_antigravity_docs_extracted_separately_from_chats_and_skips_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            brain = fake_home / ".gemini" / "antigravity" / "brain" / "conv-abc123"
            (brain / ".system_generated" / "logs").mkdir(parents=True)
            (brain / "scratch").mkdir(parents=True)

            # Transcript
            (brain / ".system_generated" / "logs" / "transcript.jsonl").write_text(
                json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>Build SCIA</USER_REQUEST>"}) + "\n",
                encoding="utf-8",
            )
            # Real blueprint artifact (with heading)
            (brain / "atmosphyre_strategic_overview_v1_1.md").write_text(
                "# ATMOSPHYRE Strategic Overview v1.1\n\nFull nightlife venue expansion roadmap and revenue model.\n",
                encoding="utf-8",
            )
            # Real artifact without heading (should humanize filename nicely)
            (brain / "scia_mikh_blueprint.md").write_text(
                "Detailed 79-section manufacturing specification for SCIA MIKH Factory operations.\n",
                encoding="utf-8",
            )
            # Scratch doc MUST be skipped
            (brain / "scratch" / "temp_notes.md").write_text(
                "# Temp Scratch\n\nThis scratch file must never be imported.\n",
                encoding="utf-8",
            )

            with patch.object(Path, "home", return_value=fake_home), patch.dict(
                os.environ, {"SEEDBRIDGE_HOME": str(Path(tmp) / "bridge")}, clear=False
            ):
                report = seedbridge_client.scan()
                by_p = {p["provider"]: p for p in report["platforms"]}
                self.assertTrue(by_p["antigravity"]["detected"])
                self.assertEqual(by_p["antigravity"]["conversation_count"], 1)

                self.assertTrue(by_p["antigravity_docs"]["detected"])
                self.assertEqual(by_p["antigravity_docs"]["conversation_count"], 2)

                docs = []
                for fpath in source_formats.candidate_conversation_files(fake_home / ".gemini" / "antigravity" / "brain", "antigravity_docs"):
                    docs.extend(source_formats.iter_conversations_from_file(fpath, fake_home / ".gemini" / "antigravity" / "brain", "antigravity_docs"))
                titles = {d["title"] for d in docs}
                self.assertEqual(titles, {"ATMOSPHYRE Strategic Overview v1.1", "SCIA MIKH Blueprint"})
                self.assertTrue(all(d["source_platform"] == "antigravity_docs" for d in docs))

    def test_streaming_takeout_gmail_mbox_skips_spam_trash_and_binary_attachments(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp) / "Downloads"
            dl.mkdir()
            takeout_zip = dl / "takeout-mail-001.zip"

            fake_pdf_b64 = base64.b64encode(b"%PDF-1.7-BINARY-ATTACHMENT-SHOULD-NOT-APPEAR" * 20).decode()
            mbox_content = (
                "From sender1@example.com Tue Oct 15 14:22:00 2026\r\n"
                "Message-ID: <msg-scia-001@example.com>\r\n"
                "From: Counsel <counsel@lawfirm.com>\r\n"
                "To: Billy <billy@seedreflections.com>\r\n"
                "Date: Tue, 15 Oct 2026 14:22:00 -0700\r\n"
                "Subject: SCIA Trademark Filing Confirmation\r\n"
                "X-Gmail-Labels: Inbox,Important,Legal\r\n"
                "MIME-Version: 1.0\r\n"
                "Content-Type: multipart/mixed; boundary=\"BOUND123\"\r\n"
                "\r\n"
                "--BOUND123\r\n"
                "Content-Type: text/plain; charset=\"utf-8\"\r\n"
                "\r\n"
                "Hi Billy, your SCIA trademark filing receipt is confirmed and attached.\r\n"
                "--BOUND123\r\n"
                "Content-Type: application/pdf; name=\"receipt.pdf\"\r\n"
                "Content-Disposition: attachment; filename=\"receipt.pdf\"\r\n"
                "Content-Transfer-Encoding: base64\r\n"
                "\r\n"
                f"{fake_pdf_b64}\r\n"
                "--BOUND123--\r\n"
                "From spammer@junk.test Wed Oct 16 10:00:00 2026\r\n"
                "From: Spammer <spammer@junk.test>\r\n"
                "Subject: Win a free cruise now!\r\n"
                "X-Gmail-Labels: Spam\r\n"
                "Content-Type: text/plain; charset=\"utf-8\"\r\n"
                "\r\n"
                "Click here for junk!\r\n"
                "From deleted@example.com Thu Oct 17 09:00:00 2026\r\n"
                "From: Old <deleted@example.com>\r\n"
                "Subject: Trashed email\r\n"
                "X-Gmail-Labels: Trash\r\n"
                "Content-Type: text/plain; charset=\"utf-8\"\r\n"
                "\r\n"
                "Should be ignored.\r\n"
            )

            with zipfile.ZipFile(takeout_zip, "w") as zf:
                zf.writestr("Takeout/Mail/All mail Including Spam and Trash.mbox", mbox_content.encode("utf-8"))

            self.assertTrue(source_formats.eligible_file(takeout_zip, "exports"))
            emails = list(source_formats.iter_conversations_from_file(takeout_zip, dl, "exports"))
            self.assertEqual(len(emails), 1)
            em = emails[0]
            self.assertEqual(em["source_platform"], "gmail")
            self.assertEqual(em["title"], "SCIA Trademark Filing Confirmation")
            self.assertTrue(em["created_at"].startswith("2026-10-15T21:22:00"))
            body = em["messages"][0]["content"]
            self.assertIn("SCIA trademark filing receipt is confirmed", body)
            self.assertNotIn("BINARY-ATTACHMENT-SHOULD-NOT-APPEAR", body)
            self.assertNotIn("free cruise", body)

    def test_local_work_folder_and_github_repo_docs_skip_build_and_git_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "my-github-repo"
            (repo / "docs").mkdir(parents=True)
            (repo / "node_modules" / "pkg").mkdir(parents=True)
            (repo / ".git").mkdir(parents=True)
            (repo / "dist").mkdir(parents=True)

            (repo / "README.md").write_text("# SeedReflections Platform\n\nCore architecture and deployment guide.\n", encoding="utf-8")
            (repo / "docs" / "roadmap.md").write_text("# Q4 Launch Roadmap\n\nMilestone 1: SeedBridge v3.2 live.\n", encoding="utf-8")
            (repo / "notes.txt").write_text("Meeting notes from investor call about LegalTrigger.\n", encoding="utf-8")
            (repo / "LICENSE.md").write_text("MIT License copyright notice text for repository.\n", encoding="utf-8")
            (repo / "settings.json").write_text('{"theme": "light"}', encoding="utf-8")
            (repo / "node_modules" / "pkg" / "README.md").write_text("# Should never be crawled\n\nDependency docs.\n", encoding="utf-8")
            (repo / "dist" / "bundle.txt").write_text("Build artifact should never be crawled.\n", encoding="utf-8")

            files = source_formats.candidate_conversation_files(repo, "folder")
            items = []
            for f in files:
                items.extend(source_formats.iter_conversations_from_file(f, repo, "folder"))

            titles = {it["title"] for it in items}
            self.assertEqual(titles, {"SeedReflections Platform", "Q4 Launch Roadmap", "Notes"})
            self.assertTrue(all(it["source_platform"] == "work_folder" for it in items))

    def test_codex_zstd_compressed_and_archived_sessions(self):
        from compression import zstd
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            sess_dir = fake_home / ".codex" / "sessions" / "2026" / "11"
            arch_dir = fake_home / ".codex" / "archived_sessions"
            sess_dir.mkdir(parents=True)
            arch_dir.mkdir(parents=True)

            lines = "\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "codex-zst-1", "cwd": "C:\\Projects\\SCIA"}}),
                json.dumps({"type": "response_item", "payload": {"role": "user", "content": "Audit SCIA pipeline"}}),
                json.dumps({"type": "response_item", "payload": {"role": "assistant", "content": "SCIA pipeline audited."}}),
            ]).encode("utf-8")
            (sess_dir / "rollout-2026-11-01.jsonl.zst").write_bytes(zstd.compress(lines))

            arch_lines = "\n".join([
                json.dumps({"type": "session_meta", "payload": {"id": "codex-arch-1"}}),
                json.dumps({"type": "response_item", "payload": {"role": "user", "content": "Archived thread question"}}),
            ]).encode("utf-8")
            (arch_dir / "rollout-archived.jsonl.zst").write_bytes(zstd.compress(arch_lines))

            with patch.object(Path, "home", return_value=fake_home), patch.dict(
                os.environ,
                {"CODEX_HOME": str(fake_home / ".codex"), "SEEDBRIDGE_HOME": str(Path(tmp) / "bridge")},
                clear=False,
            ):
                report = seedbridge_client.scan()
                by_p = {p["provider"]: p for p in report["platforms"]}
                self.assertTrue(by_p["codex"]["detected"])
                self.assertEqual(by_p["codex"]["file_count"], 2)
                self.assertEqual(by_p["codex"]["conversation_count"], 2)


if __name__ == "__main__":
    unittest.main()
