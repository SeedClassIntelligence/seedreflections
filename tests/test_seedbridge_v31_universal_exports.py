"""Tests for SeedBridge v3.1 Universal Export & Multi-Part Google Takeout Engine:
- Google Takeout ZIPs with hundreds of skipped photos/videos ahead of AI data
- Gemini Apps MyActivity.json and MyActivity.html
- Google AI Studio extensionless & .json prompt files (Takeout + local/Drive folder)
- Google Takeout Calendar (.ics) and Google Keep (.json, skipping trashed)
- xAI Grok (prod-grok-backend.json)
- 50GB local ZIP limit and fast central-directory ZIP fingerprinting
- Per-item platform preservation in hosted tenant_archive_store
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import archive_store
import google_drive
import seedbridge_client
import tenant_archive_store
from cli.cli_anything.seedreflections.core import source_formats


class SeedBridgeV31UniversalExportTests(unittest.TestCase):
    def test_google_takeout_zip_past_250_media_files_extracts_all_ai_and_calendar_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp) / "Downloads"
            dl.mkdir()
            takeout_zip = dl / "takeout-20261209T010101Z-001.zip"

            gemini_json = [
                {
                    "header": "Gemini Apps",
                    "title": "Prompted Design SeedReflections architecture",
                    "time": "2026-11-12T15:30:00.000Z",
                    "safeHtmlItem": [
                        {"html": "<p>Here is a clean modular <strong>SeedReflections</strong> plan.</p>"}
                    ],
                }
            ]
            gemini_html = """<!DOCTYPE html><html><body>
            <div class="outer-cell">
              <div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">
                Prompted How do I export Google AI Studio?<br>
                Nov 20, 2026, 2:15:00 PM PST<br>
                <p>Open Google Drive and download the Google AI Studio folder as a ZIP.</p>
              </div>
            </div>
            </body></html>"""
            ai_studio_prompt = {
                "runSettings": {"model": "models/gemini-2.5-pro"},
                "chunkedPrompt": {
                    "chunks": [
                        {"role": "user", "text": "Map out the SCIA MIKH Factory roadmap."},
                        {"role": "model", "text": "Thinking privately...", "isThought": True},
                        {"role": "model", "text": "Phase 1: Foundation. Phase 2: Verification."},
                    ]
                },
            }
            calendar_ics = (
                "BEGIN:VCALENDAR\r\n"
                "X-WR-CALNAME:Billy Founder Schedule\r\n"
                "BEGIN:VEVENT\r\n"
                "DTSTART:20261215T170000Z\r\n"
                "SUMMARY:SeedReflections Launch Review\r\n"
                "LOCATION:Las Vegas HQ\r\n"
                "DESCRIPTION:Review SeedBridge v3.1 and\r\n"
                "  final launch checklist\r\n"
                "END:VEVENT\r\n"
                "END:VCALENDAR\r\n"
            )
            keep_active = {
                "title": "ATMOSPHYRE Ideas",
                "textContent": "Book live audio engineer and lighting rig.",
                "isTrashed": False,
                "labels": [{"name": "Business"}],
                "userEditedTimestampUsec": 1765000000000000,
            }
            keep_trashed = {
                "title": "Old grocery list",
                "textContent": "Milk",
                "isTrashed": True,
            }

            with zipfile.ZipFile(takeout_zip, "w") as zf:
                # Write 260 photo/video entries FIRST to prove we never truncate at 200 and skip media cleanly
                for i in range(260):
                    zf.writestr(f"Takeout/Google Photos/2026/IMG_{i:04d}.jpg", b"\xff\xd8\xff\xe0fakejpg")
                zf.writestr("Takeout/Google Photos/2026/CLIP_0001.mp4", b"\x00\x00\x00\x18ftypmp42")
                zf.writestr("Takeout/My Activity/Gemini Apps/MyActivity.json", json.dumps(gemini_json))
                zf.writestr("Takeout/My Activity/Gemini Apps/MyActivity.html", gemini_html)
                # Extensionless Google AI Studio prompt file (exact Google Drive Takeout format!)
                zf.writestr("Takeout/Drive/Google AI Studio/SCIA Factory Roadmap", json.dumps(ai_studio_prompt))
                zf.writestr("Takeout/Calendar/primary.ics", calendar_ics)
                zf.writestr("Takeout/Keep/ATMOSPHYRE.json", json.dumps(keep_active))
                zf.writestr("Takeout/Keep/trashed.json", json.dumps(keep_trashed))

            # Unrelated photo-only ZIP must still be ignored
            with zipfile.ZipFile(dl / "takeout-photos-only.zip", "w") as zf:
                zf.writestr("Takeout/Google Photos/2026/IMG_9999.jpg", b"\xff\xd8\xff\xe0fake")

            files = source_formats.candidate_conversation_files(dl, "exports")
            self.assertEqual([f.name for f in files], [takeout_zip.name])

            items = list(source_formats.iter_conversations_from_file(takeout_zip, dl, "exports"))
            by_plat = {}
            for it in items:
                by_plat.setdefault(it["source_platform"], []).append(it)

            # Gemini JSON + Gemini HTML = 2 conversations
            self.assertEqual(len(by_plat.get("gemini", [])), 2)
            # AI Studio prompt (extensionless, internal thought stripped!)
            self.assertEqual(len(by_plat.get("google_ai_studio", [])), 1)
            ais = by_plat["google_ai_studio"][0]
            self.assertEqual(ais["title"], "SCIA Factory Roadmap")
            self.assertEqual(len(ais["messages"]), 2)
            self.assertNotIn("Thinking privately", ais["messages"][1]["content"])
            # Calendar ICS
            self.assertEqual(len(by_plat.get("google_calendar", [])), 1)
            cal = by_plat["google_calendar"][0]
            self.assertIn("Billy Founder Schedule", cal["title"])
            self.assertIn("SeedReflections Launch Review", cal["messages"][0]["content"])
            self.assertIn("final launch checklist", cal["messages"][0]["content"])
            # Keep active note (trashed skipped!)
            self.assertEqual(len(by_plat.get("google_keep", [])), 1)
            self.assertEqual(by_plat["google_keep"][0]["title"], "ATMOSPHYRE Ideas")

            # Verify hosted tenant_archive_store preserves every distinct source_platform
            db_path = Path(tmp) / "hosted.db"
            with patch.object(archive_store, "DB_PATH", db_path), patch.object(tenant_archive_store, "DB_PATH", db_path):
                res = tenant_archive_store.import_json("ws-takeout", json.dumps({"conversations": items}), "exports-seedbridge.json")
                self.assertEqual(res["conversations"], 5)
                saved = tenant_archive_store.list_conversations("ws-takeout", limit=50)
                saved_platforms = {row["platform"] for row in saved}
                self.assertEqual(saved_platforms, {"gemini", "google_ai_studio", "google_calendar", "google_keep"})

    def test_grok_export_and_local_google_ai_studio_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            dl = fake_home / "Downloads"
            ais_dir = dl / "Google AI Studio"
            ais_dir.mkdir(parents=True)

            # Local extensionless AI Studio prompt file
            (ais_dir / "LegalTrigger Drafting Prompt").write_text(
                json.dumps({
                    "runSettings": {"model": "models/gemini-2.5-pro"},
                    "chunkedPrompt": {"chunks": [{"role": "user", "text": "Draft motion template"}]},
                }),
                encoding="utf-8",
            )

            # Grok export ZIP in Downloads
            grok_payload = {
                "conversations": [
                    {
                        "conversation": {"id": "grok-1", "title": "Grok API Research", "create_time": "2026-12-01T10:00:00Z"},
                        "responses": [
                            {"response": {"_id": "r1", "sender": "human", "message": "Compare open weights models"}},
                            {"response": {"_id": "r2", "sender": "assistant", "message": "Qwen 4 and DeepSeek V4 lead."}},
                        ],
                    }
                ]
            }
            with zipfile.ZipFile(dl / "grok-export.zip", "w") as zf:
                zf.writestr("prod-grok-backend.json", json.dumps(grok_payload))

            with patch.object(Path, "home", return_value=fake_home), patch.dict(
                os.environ, {"SEEDBRIDGE_HOME": str(Path(tmp) / "bridge")}, clear=False
            ):
                report = seedbridge_client.scan()
                by_p = {p["provider"]: p for p in report["platforms"]}
                self.assertTrue(by_p["google_ai_studio"]["detected"])
                self.assertEqual(by_p["google_ai_studio"]["conversation_count"], 1)
                self.assertTrue(by_p["exports"]["detected"])
                # Exports sees both grok-export.zip AND the Downloads/Google AI Studio folder
                self.assertGreaterEqual(by_p["exports"]["conversation_count"], 2)

    def test_large_zip_limit_and_fast_fingerprint_and_google_drive_mime_support(self):
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "takeout-part-001.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("Takeout/My Activity/Gemini Apps/MyActivity.json", "[]")
            self.assertEqual(seedbridge_client._file_limit(zpath), 50 * 1024 * 1024 * 1024)

            # Force fast ZIP fingerprint threshold low to verify deterministic central-directory hash
            with patch.object(seedbridge_client, "FAST_ZIP_HASH_THRESHOLD", 1):
                h1 = seedbridge_client._file_sha256(zpath)
                h2 = seedbridge_client._file_sha256(zpath)
                self.assertEqual(h1, h2)
                self.assertEqual(len(h1), 64)

        self.assertIn("application/json", google_drive.DOWNLOADS)
        self.assertIn("application/vnd.google-makersuite.prompt", google_drive.DOWNLOADS)


if __name__ == "__main__":
    unittest.main()
