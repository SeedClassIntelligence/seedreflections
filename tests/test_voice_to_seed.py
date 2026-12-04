"""Tests for lightweight API-backed Audio & Voice-to-Seed transcription:
- Strict billing mode isolation ('platform' vs 'own_key', no silent cross-billing)
- Real provider usage-based spend settlement and monthly cap enforcement
- Bounded upload reads (HTTP 413 fail-closed)
- Voice Seed archive import (transcript + audio SHA-256 hash)
"""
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
import spend_ledger
from scia_api.app import create_app
from scia_api.audio_transcribe import MAX_AUDIO_BYTES, detect_audio_mime, estimate_audio_reservation_usd
from scia_api.model_gateway_v2 import ModelGatewayV2

_CLEAR_AUDIO_ENV = {
    "OPENAI_API_KEY": "",
    "SEED_REFLECTIONS_OPENAI_API_KEY": "",
    "GEMINI_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "SEED_REFLECTIONS_GEMINI_API_KEY": "",
    "SEED_REFLECTIONS_MANAGED_API_KEY": "",
}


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

    def test_billing_mode_strictly_isolates_platform_and_own_key_on_both_audio_routes(self):
        seen_keys: list[tuple[str, str]] = []

        def recording_transport(provider, model, api_key, filename, mime, raw):
            seen_keys.append((provider, api_key))
            return {
                "transcript": "Strictly respect the selected billing mode for every voice note.",
                "prompt_tokens": 1200,
                "completion_tokens": 25,
                "duration_seconds": 30.0 if provider == "openai" else None,
            }

        # Case A: ONLY platform key is configured (NO workspace BYOK key).
        # - billed="own_key" MUST fail closed (never silently charge SeedReflections' platform key!)
        # - billed="platform" MUST succeed using ONLY the platform key.
        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "GEMINI_API_KEY": "plat-gem-key"}, clear=False):
            gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
            app = create_app(mode="local", data_dir=self.root / "data_a", gateway=gw, legacy_platform_enabled=False)
            app.state.runtime.audio_transport_fn = recording_transport
            with TestClient(app) as client:
                r_own_t = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("clip.webm", b"OggS-audio-a", "audio/webm")},
                    data={"billed": "own_key"},
                )
                self.assertEqual(r_own_t.status_code, 422, r_own_t.text)
                self.assertIn("Use my own model account", r_own_t.json()["detail"])

                r_own_a = client.post(
                    "/api/v2/work/extract-attachment",
                    files={"file": ("clip.mp3", b"ID3-audio-a", "audio/mpeg")},
                    data={"billed": "own_key"},
                )
                self.assertEqual(r_own_a.status_code, 422, r_own_a.text)
                self.assertEqual(seen_keys, [], "Platform key must NEVER be invoked when billed='own_key'")

                r_plat = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("clip.webm", b"OggS-audio-a", "audio/webm")},
                    data={"billed": "platform"},
                )
                self.assertEqual(r_plat.status_code, 200, r_plat.text)
                self.assertEqual(r_plat.json()["billed"], "platform")
                self.assertEqual(seen_keys[-1], ("gemini", "plat-gem-key"))

        # Case B: ONLY workspace BYOK key is saved (NO platform keys configured).
        # - billed="platform" MUST fail closed (never silently charge user's own key!)
        # - billed="own_key" MUST succeed using ONLY the user's BYOK key with $0 platform spend.
        seen_keys.clear()
        with patch.dict(os.environ, _CLEAR_AUDIO_ENV, clear=False):
            gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
            with patch.object(gw, "resolve_workspace_key", side_effect=lambda ws, p: "user-byok-oai" if p == "openai" else ""):
                app = create_app(mode="local", data_dir=self.root / "data_b", gateway=gw, legacy_platform_enabled=False)
                app.state.runtime.audio_transport_fn = recording_transport
                with TestClient(app) as client:
                    r_plat_t = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("clip.webm", b"OggS-audio-b", "audio/webm")},
                        data={"billed": "platform"},
                    )
                    self.assertEqual(r_plat_t.status_code, 422, r_plat_t.text)
                    self.assertIn("platform audio transcription is not configured", r_plat_t.json()["detail"].lower())

                    r_plat_a = client.post(
                        "/api/v2/work/extract-attachment",
                        files={"file": ("clip.m4a", b"ftypM4A-audio-b", "audio/mp4")},
                        data={"billed": "platform"},
                    )
                    self.assertEqual(r_plat_a.status_code, 422, r_plat_a.text)
                    self.assertEqual(seen_keys, [], "User BYOK key must NEVER be invoked when billed='platform'")

                    r_own_ok = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("clip.m4a", b"ftypM4A-audio-b", "audio/mp4")},
                        data={"billed": "own_key", "provider": "openai"},
                    )
                    self.assertEqual(r_own_ok.status_code, 200, r_own_ok.text)
                    d_own = r_own_ok.json()
                    self.assertEqual(d_own["billed"], "own_key")
                    self.assertEqual(d_own["cost_usd"], 0.0)
                    self.assertEqual(d_own["cost_basis"], "own_key")
                    self.assertEqual(seen_keys[-1], ("openai", "user-byok-oai"))

                    # Both keys present simultaneously: billed="platform" MUST still pick platform key, not user BYOK.
                    with patch.dict(os.environ, {"OPENAI_API_KEY": "plat-oai-key"}, clear=False):
                        r_both_plat = client.post(
                            "/api/v2/work/extract-attachment",
                            files={"file": ("memo.wav", b"RIFF-audio-c", "audio/wav")},
                            data={"billed": "platform", "provider": "openai"},
                        )
                        self.assertEqual(r_both_plat.status_code, 200, r_both_plat.text)
                        self.assertEqual(r_both_plat.json()["billed"], "platform")
                        self.assertEqual(seen_keys[-1], ("openai", "plat-oai-key"))

    def test_usage_based_spend_settlement_and_monthly_budget_cap(self):
        calls = {"n": 0}

        def metered_openai_transport(provider, model, api_key, filename, mime, raw):
            calls["n"] += 1
            # 120 seconds (2.0 minutes) of gpt-4o-mini-transcribe @ $0.003/min = $0.006 exact
            return {
                "transcript": "Two-minute planning voice memo saved as a seed.",
                "model": "gpt-4o-mini-transcribe",
                "duration_seconds": 120.0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
            }

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "plat-oai-key"}, clear=False):
            # 1. Exact usage settlement differs from naive file-size reservation
            gw = ModelGatewayV2(monthly_budget_usd=0.05, kill_switch_fn=lambda: False)
            app = create_app(mode="local", data_dir=self.root / "data_cap", gateway=gw, legacy_platform_enabled=False)
            app.state.runtime.audio_transport_fn = metered_openai_transport
            with TestClient(app) as client:
                small_bytes = b"RIFF" + (b"x" * 1024)
                res_usd = estimate_audio_reservation_usd("openai", "gpt-4o-mini-transcribe", len(small_bytes))
                r1 = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("two-min.wav", small_bytes, "audio/wav")},
                    data={"billed": "platform", "save_as_source": "true", "title": "Founder Voice Architecture Note"},
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                d1 = r1.json()
                self.assertEqual(d1["cost_basis"], "provider_usage")
                self.assertAlmostEqual(d1["cost_usd"], 0.006, places=6)
                self.assertNotAlmostEqual(d1["cost_usd"], res_usd, places=6)
                self.assertEqual(d1["duration_seconds"], 120.0)
                self.assertTrue(d1["saved_conversation_id"])
                self.assertEqual(len(d1["sha256"]), 64)

                # Ledger settled to exact provider usage ($0.006), no pending holds left behind
                ledger_tot = spend_ledger.month_total("platform")
                self.assertAlmostEqual(ledger_tot["cost_usd"], 0.006, places=6)
                self.assertEqual(spend_ledger.pending_calls(), [])

                # Verify saved Voice Seed is retrievable in the Library
                loaded = app.state.runtime.repo.get_conversation("local", d1["saved_conversation_id"])
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded["conversation"]["platform"], "voice_memo")
                self.assertIn("Two-minute planning voice memo", loaded["messages"][0]["content"])

            # 2. Monthly budget cap blocks BEFORE sending when reservation exceeds remaining cap
            tight_gw = ModelGatewayV2(monthly_budget_usd=0.0065, kill_switch_fn=lambda: False)
            app2 = create_app(mode="local", data_dir=self.root / "data_cap2", gateway=tight_gw, legacy_platform_enabled=False)
            app2.state.runtime.audio_transport_fn = metered_openai_transport
            before_calls = calls["n"]
            with TestClient(app2) as client2:
                r_cap = client2.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("over-cap.wav", b"RIFF" + (b"y" * 60_000), "audio/wav")},
                    data={"billed": "platform"},
                )
                self.assertEqual(r_cap.status_code, 422, r_cap.text)
                self.assertIn("budget cap", r_cap.json()["detail"].lower())
                self.assertEqual(calls["n"], before_calls, "Over-budget audio call must NOT reach provider")

    def test_bounded_upload_rejects_oversized_audio_with_413(self):
        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "plat-oai-key"}, clear=False):
            app = create_app(mode="local", data_dir=self.root / "data_big", legacy_platform_enabled=False)
            with patch("scia_api.routers.work.MAX_AUDIO_BYTES", 1024), patch("scia_api.routers.work.MAX_ATTACHMENT_BYTES", 1024):
                with TestClient(app) as client:
                    r_t = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("huge.webm", b"A" * 2048, "audio/webm")},
                        data={"billed": "platform"},
                    )
                    self.assertEqual(r_t.status_code, 413)

                    r_a = client.post(
                        "/api/v2/work/extract-attachment",
                        files={"file": ("huge.mp3", b"B" * 2048, "audio/mpeg")},
                        data={"billed": "platform"},
                    )
                    self.assertEqual(r_a.status_code, 413)

    def test_kill_switch_blocks_audio_transcription(self):
        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "sk-test-key"}, clear=False):
            gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: True)
            app = create_app(mode="local", data_dir=self.root / "data_ks", gateway=gw, legacy_platform_enabled=False)
            with TestClient(app) as client:
                r = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("blocked.wav", b"RIFF-audio", "audio/wav")},
                    data={"billed": "platform"},
                )
                self.assertEqual(r.status_code, 422)
                self.assertIn("kill switch", r.json()["detail"].lower())

    def test_openai_whisper_fallback_respects_budget_cap_on_120kb_recording(self):
        """A 120 KB recording that falls back from gpt-4o-mini-transcribe to whisper-1 ($0.012 for 2 min)
        must reserve at least $0.012 and fail closed when remaining budget is $0.010."""
        http_calls: list[str] = []

        class _FakeResp:
            def __init__(self, status_code: int, payload: dict):
                self.status_code = status_code
                self._payload = payload

            def json(self):
                return self._payload

        class _FakeOpenAIClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def post(self, url, headers=None, data=None, files=None, json=None):
                model = (data or {}).get("model", "")
                http_calls.append(model)
                if model == "gpt-4o-mini-transcribe":
                    return _FakeResp(404, {"error": {"message": "model not available"}})
                return _FakeResp(
                    200,
                    {
                        "text": "Complete two-minute Whisper fallback transcript.",
                        "duration": 120.0,
                    },
                )

        audio_120kb = b"OggS" + (b"z" * (120_000 - 4))
        self.assertGreaterEqual(
            estimate_audio_reservation_usd("openai", "gpt-4o-mini-transcribe", len(audio_120kb)),
            0.012,
        )

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "plat-oai-key"}, clear=False):
            with patch("scia_api.audio_transcribe.httpx.Client", _FakeOpenAIClient):
                # 1. Nearly exhausted budget ($0.010): MUST fail closed BEFORE calling OpenAI
                tight_gw = ModelGatewayV2(monthly_budget_usd=0.010, kill_switch_fn=lambda: False)
                app_tight = create_app(mode="local", data_dir=self.root / "data_fb_tight", gateway=tight_gw, legacy_platform_enabled=False)
                with TestClient(app_tight) as c_tight:
                    r_block = c_tight.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("voice-2min.ogg", audio_120kb, "audio/ogg")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_block.status_code, 422, r_block.text)
                    self.assertIn("budget cap", r_block.json()["detail"].lower())
                    self.assertEqual(http_calls, [], "Budget cap must block before OpenAI request/fallback")

                # 2. Sufficient budget ($0.015): fallback to whisper-1 succeeds and settles $0.012 exactly
                ok_gw = ModelGatewayV2(monthly_budget_usd=0.015, kill_switch_fn=lambda: False)
                app_ok = create_app(mode="local", data_dir=self.root / "data_fb_ok", gateway=ok_gw, legacy_platform_enabled=False)
                with TestClient(app_ok) as c_ok:
                    r_ok = c_ok.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("voice-2min.ogg", audio_120kb, "audio/ogg")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_ok.status_code, 200, r_ok.text)
                    d_ok = r_ok.json()
                    self.assertEqual(http_calls, ["gpt-4o-mini-transcribe", "whisper-1"])
                    self.assertEqual(d_ok["model"], "whisper-1")
                    self.assertEqual(d_ok["cost_basis"], "provider_usage")
                    self.assertAlmostEqual(d_ok["cost_usd"], 0.012, places=6)
                    self.assertAlmostEqual(spend_ledger.month_total("platform")["cost_usd"], 0.012, places=6)

    def test_gemini_partial_max_tokens_transcript_fails_closed_without_saving_source(self):
        """If Gemini stops with finishReason=MAX_TOKENS, never save a truncated transcript as a complete source,
        while still settling actual provider usage on the spend ledger."""
        finish_state = {"reason": "MAX_TOKENS"}

        class _FakeResp:
            def __init__(self, status_code: int, payload: dict):
                self.status_code = status_code
                self._payload = payload

            def json(self):
                return self._payload

        class _FakeGeminiClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def post(self, url, headers=None, data=None, files=None, json=None):
                return _FakeResp(
                    200,
                    {
                        "candidates": [
                            {
                                "finishReason": finish_state["reason"],
                                "content": {"parts": [{"text": "This transcript cut off mid-sentence because"}]},
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 3200,
                            "candidatesTokenCount": 4096 if finish_state["reason"] == "MAX_TOKENS" else 12,
                        },
                    },
                )

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "GEMINI_API_KEY": "plat-gem-key"}, clear=False):
            with patch("scia_api.audio_transcribe.httpx.Client", _FakeGeminiClient):
                gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
                app = create_app(mode="local", data_dir=self.root / "data_gem_trunc", gateway=gw, legacy_platform_enabled=False)
                with TestClient(app) as client:
                    # 1. MAX_TOKENS -> HTTP 422, zero saved conversations, spend settled accurately
                    r_trunc = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("long-memo.webm", b"OggS-long-audio", "audio/webm")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true", "title": "Should Not Save"},
                    )
                    self.assertEqual(r_trunc.status_code, 422, r_trunc.text)
                    self.assertIn("MAX_TOKENS", r_trunc.json()["detail"])
                    self.assertEqual(app.state.runtime.repo.list_conversations("local", limit=10), [])
                    self.assertGreater(spend_ledger.month_total("platform")["cost_usd"], 0.0)
                    self.assertEqual(spend_ledger.pending_calls(), [])

                    # 2. STOP -> succeeds and saves cleanly
                    finish_state["reason"] = "STOP"
                    r_ok = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("short-memo.webm", b"OggS-short-audio", "audio/webm")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true", "title": "Complete Gemini Seed"},
                    )
                    self.assertEqual(r_ok.status_code, 200, r_ok.text)
                    self.assertTrue(r_ok.json()["saved_conversation_id"])
                    self.assertEqual(r_ok.json()["cost_basis"], "provider_usage")

    def test_workspace_css_maintains_zero_important(self):
        css_text = (ROOT / "web" / "src" / "embed" / "agent-workspace.css").read_text(encoding="utf-8")
        self.assertNotIn("!important", css_text)


if __name__ == "__main__":
    unittest.main()
