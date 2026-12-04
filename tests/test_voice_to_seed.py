"""Tests for lightweight API-backed Audio & Voice-to-Seed transcription (zero local Whisper bloat)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import archive_store
import secret_store
from scia_api.app import create_app
from scia_api.audio_transcribe import MAX_AUDIO_BYTES, detect_audio_mime
from scia_api.model_gateway_v2 import ModelGatewayV2


class VoiceToSeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        db = self.root / "archive.db"
        self.patches = [
            patch.object(archive_store, "DB_PATH", db),
            patch.object(secret_store, "DB_PATH", db),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def test_detect_audio_mime_normalizes_supported_formats(self):
        self.assertEqual(detect_audio_mime("memo.webm", "audio/webm;codecs=opus"), "audio/webm")
        self.assertEqual(detect_audio_mime("clip.webm", "video/webm"), "audio/webm")
        self.assertEqual(detect_audio_mime("note.m4a", None), "audio/mp4")
        self.assertEqual(detect_audio_mime("podcast.mp3", "audio/mp3"), "audio/mpeg")
        self.assertEqual(detect_audio_mime("recording.wav", "audio/x-wav"), "audio/wav")
        self.assertEqual(detect_audio_mime("voice.ogg", None), "audio/ogg")
        self.assertEqual(detect_audio_mime("studio.flac", None), "audio/flac")
        self.assertEqual(detect_audio_mime("notes.pdf", "application/pdf"), "")

    def test_transcribe_fails_closed_without_openai_or_gemini_key(self):
        clean_env = {
            k: ""
            for k in (
                "OPENAI_API_KEY",
                "SEED_REFLECTIONS_OPENAI_API_KEY",
                "GEMINI_API_KEY",
                "GOOGLE_API_KEY",
                "SEED_REFLECTIONS_GEMINI_API_KEY",
                "SEED_REFLECTIONS_MANAGED_API_KEY",
            )
        }
        with patch.dict(os.environ, clean_env, clear=False):
            app = create_app(mode="local", data_dir=self.root / "data", legacy_platform_enabled=False)
            with TestClient(app) as client:
                resp = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("idea.webm", b"RIFF-fake-audio-bytes", "audio/webm")},
                )
                self.assertEqual(resp.status_code, 422)
                self.assertIn("OpenAI or Gemini", resp.json()["detail"])

    def test_transcribe_uses_byok_and_saves_voice_seed_to_library(self):
        seen_calls: list[tuple[str, str, str, int]] = []

        def fake_audio_transport(provider, model, api_key, filename, mime, raw):
            seen_calls.append((provider, model, mime, len(raw)))
            return "Build a single searchable archive across every AI platform and verify every quote."

        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "",
                "SEED_REFLECTIONS_OPENAI_API_KEY": "",
                "GEMINI_API_KEY": "gem-platform-test-key",
            },
            clear=False,
        ):
            gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
            app = create_app(mode="local", data_dir=self.root / "data", gateway=gw, legacy_platform_enabled=False)
            app.state.runtime.audio_transport_fn = fake_audio_transport

            with TestClient(app) as client:
                # 1. Dictation only (save_as_source=false)
                r1 = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("quick-idea.webm", b"OggS-fake-voice-clip-1234", "audio/webm")},
                    data={"save_as_source": "false"},
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                d1 = r1.json()
                self.assertEqual(d1["provider"], "gemini")
                self.assertEqual(d1["billed"], "platform")
                self.assertIsNone(d1["saved_conversation_id"])
                self.assertIn("single searchable archive", d1["transcript"])

                # 2. Save directly as a Voice Seed in the searchable Library (save_as_source=true)
                r2 = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("founder-memo.m4a", b"ftypM4A-fake-voice-memo-5678", "audio/mp4")},
                    data={"save_as_source": "true", "title": "Founder Voice Architecture Note"},
                )
                self.assertEqual(r2.status_code, 200, r2.text)
                d2 = r2.json()
                self.assertTrue(d2["saved_conversation_id"])
                self.assertEqual(len(d2["sha256"]), 64)

                # Verify saved voice memo is retrievable from the Library
                loaded = app.state.runtime.repo.get_conversation("local", d2["saved_conversation_id"])
                self.assertIsNotNone(loaded)
                conv = loaded["conversation"]
                self.assertEqual(conv.get("platform"), "voice_memo")
                self.assertEqual(conv["title"], "Founder Voice Architecture Note")
                self.assertIn("verify every quote", loaded["messages"][0]["content"])

                # 3. Uploading an audio file via /api/v2/work/extract-attachment returns kind="audio"
                r3 = client.post(
                    "/api/v2/work/extract-attachment",
                    files={"file": ("meeting-snippet.mp3", b"ID3-fake-mp3-audio", "audio/mpeg")},
                )
                self.assertEqual(r3.status_code, 200, r3.text)
                d3 = r3.json()
                self.assertEqual(d3["kind"], "audio")
                self.assertIn("single searchable archive", d3["text"])

                # 4. Empty audio fails with 400
                r4 = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("empty.webm", b"", "audio/webm")},
                )
                self.assertEqual(r4.status_code, 400)

        self.assertEqual(len(seen_calls), 3)

    def test_kill_switch_blocks_audio_transcription(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-key"}, clear=False):
            gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: True)
            app = create_app(mode="local", data_dir=self.root / "data", gateway=gw, legacy_platform_enabled=False)
            with TestClient(app) as client:
                r = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("blocked.wav", b"RIFF-audio", "audio/wav")},
                )
                self.assertEqual(r.status_code, 422)
                self.assertIn("kill switch", r.json()["detail"].lower())

    def test_workspace_css_maintains_zero_important(self):
        css_text = (ROOT / "web" / "src" / "embed" / "agent-workspace.css").read_text(encoding="utf-8")
        self.assertNotIn("!important", css_text)


if __name__ == "__main__":
    unittest.main()
