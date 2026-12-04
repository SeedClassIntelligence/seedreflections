"""Tests for lightweight API-backed Audio & Voice-to-Seed transcription:
- Strict billing mode isolation ('platform' vs 'own_key', no silent cross-billing)
- Real provider usage-based spend settlement and defensible worst-case budget cap enforcement
  (including verified container duration probing and 60 KB low-bitrate whisper-1 fallback)
- Bounded upload reads (HTTP 413 fail-closed)
- Strict Gemini finishReason=='STOP' certification (rejecting MAX_TOKENS and missing/empty finishReason)
- Voice Seed archive import (transcript + audio SHA-256 hash)
"""
from __future__ import annotations

import io
import os
import struct
import sys
import tempfile
import unittest
import wave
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
from scia_api.audio_transcribe import (
    MAX_AUDIO_BYTES,
    detect_audio_mime,
    estimate_audio_reservation_usd,
    probe_audio_duration_seconds,
)
from scia_api.model_gateway_v2 import ModelGatewayV2

_CLEAR_AUDIO_ENV = {
    "OPENAI_API_KEY": "",
    "SEED_REFLECTIONS_OPENAI_API_KEY": "",
    "GEMINI_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "SEED_REFLECTIONS_GEMINI_API_KEY": "",
    "SEED_REFLECTIONS_MANAGED_API_KEY": "",
}


def _make_wav_bytes(duration_seconds: float, sample_rate: int = 8000) -> bytes:
    """Create a real, valid PCM WAV container of exact duration using Python stdlib wave."""
    buf = io.BytesIO()
    nframes = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(1)  # 8-bit PCM keeps test payloads compact
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x80" * nframes)
    return buf.getvalue()


def _make_ogg_opus_bytes(duration_seconds: float, total_bytes: int = 60_000, pre_skip: int = 312) -> bytes:
    """Build minimal valid Ogg-Opus page headers carrying exact 48 kHz granule duration at a target byte size."""
    head_page = b"OggS" + b"\x00\x02" + struct.pack("<q", 0) + b"\x00" * 13 + b"OpusHead\x01\x01" + struct.pack("<H", pre_skip) + b"\x00" * 8
    granule = pre_skip + int(duration_seconds * 48_000)
    tail_page = b"OggS" + b"\x00\x04" + struct.pack("<q", granule) + b"\x00" * 16
    pad_len = max(0, total_bytes - len(head_page) - len(tail_page))
    return head_page + (b"\x00" * pad_len) + tail_page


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

    def test_detect_audio_mime_and_duration_probing(self):
        self.assertEqual(detect_audio_mime("memo.webm", "audio/webm;codecs=opus"), "audio/webm")
        self.assertEqual(detect_audio_mime("clip.webm", "video/webm"), "audio/webm")
        self.assertEqual(detect_audio_mime("note.m4a", None), "audio/mp4")
        self.assertEqual(detect_audio_mime("podcast.mp3", "audio/mp3"), "audio/mpeg")
        self.assertEqual(detect_audio_mime("recording.wav", "audio/x-wav"), "audio/wav")
        self.assertEqual(detect_audio_mime("voice.ogg", None), "audio/ogg")
        self.assertEqual(detect_audio_mime("studio.flac", None), "audio/flac")
        self.assertEqual(detect_audio_mime("notes.pdf", "application/pdf"), "")

        wav_30s = _make_wav_bytes(30.0)
        self.assertAlmostEqual(probe_audio_duration_seconds(wav_30s, "audio/wav") or 0.0, 30.0, places=2)
        self.assertAlmostEqual(
            estimate_audio_reservation_usd("openai", "gpt-4o-mini-transcribe", len(wav_30s), verified_duration_seconds=30.0),
            0.003,
            places=6,
        )

        ogg_60kb_2min = _make_ogg_opus_bytes(120.0, total_bytes=60_000)
        self.assertAlmostEqual(probe_audio_duration_seconds(ogg_60kb_2min, "audio/ogg") or 0.0, 120.0, places=2)
        self.assertAlmostEqual(
            estimate_audio_reservation_usd("openai", "gpt-4o-mini-transcribe", len(ogg_60kb_2min), verified_duration_seconds=120.0),
            0.012,
            places=6,
        )

        # Unverified compressed bytes reserve the defensible 15-min ceiling ($0.090 on OpenAI)
        self.assertIsNone(probe_audio_duration_seconds(b"ID3" + b"\x00" * 60_000, "audio/mpeg"))
        self.assertGreaterEqual(
            estimate_audio_reservation_usd("openai", "gpt-4o-mini-transcribe", 60_000, verified_duration_seconds=None),
            0.090,
        )

    def test_billing_mode_strictly_isolates_platform_and_own_key_on_both_audio_routes(self):
        seen_keys: list[tuple[str, str]] = []

        def recording_transport(provider, model, api_key, filename, mime, raw):
            seen_keys.append((provider, api_key))
            return {
                "transcript": "Strictly respect the selected billing mode for every voice note.",
                "prompt_tokens": 1200,
                "completion_tokens": 25,
                "duration_seconds": 30.0 if provider == "openai" else None,
                "finish_reason": "STOP" if provider == "gemini" else "",
            }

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

                    with patch.dict(os.environ, {"OPENAI_API_KEY": "plat-oai-key"}, clear=False):
                        r_both_plat = client.post(
                            "/api/v2/work/extract-attachment",
                            files={"file": ("memo.wav", _make_wav_bytes(10.0), "audio/wav")},
                            data={"billed": "platform", "provider": "openai"},
                        )
                        self.assertEqual(r_both_plat.status_code, 200, r_both_plat.text)
                        self.assertEqual(r_both_plat.json()["billed"], "platform")
                        self.assertEqual(seen_keys[-1], ("openai", "plat-oai-key"))

    def test_usage_based_spend_settlement_and_monthly_budget_cap(self):
        calls = {"n": 0}

        def metered_openai_transport(provider, model, api_key, filename, mime, raw):
            calls["n"] += 1
            return {
                "transcript": "Two-minute planning voice memo saved as a seed.",
                "model": "gpt-4o-mini-transcribe",
                "duration_seconds": 120.0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
            }

        wav_2min = _make_wav_bytes(120.0, sample_rate=4000)  # valid 120s WAV (~480 KB)
        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "plat-oai-key"}, clear=False):
            gw = ModelGatewayV2(monthly_budget_usd=0.05, kill_switch_fn=lambda: False)
            app = create_app(mode="local", data_dir=self.root / "data_cap", gateway=gw, legacy_platform_enabled=False)
            app.state.runtime.audio_transport_fn = metered_openai_transport
            with TestClient(app) as client:
                r1 = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("two-min.wav", wav_2min, "audio/wav")},
                    data={"billed": "platform", "save_as_source": "true", "title": "Founder Voice Architecture Note"},
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                d1 = r1.json()
                self.assertEqual(d1["cost_basis"], "provider_usage")
                self.assertAlmostEqual(d1["cost_usd"], 0.006, places=6)
                self.assertEqual(d1["duration_seconds"], 120.0)
                self.assertTrue(d1["saved_conversation_id"])
                self.assertEqual(len(d1["sha256"]), 64)

                ledger_tot = spend_ledger.month_total("platform")
                self.assertAlmostEqual(ledger_tot["cost_usd"], 0.006, places=6)
                self.assertEqual(spend_ledger.pending_calls(), [])

                loaded = app.state.runtime.repo.get_conversation("local", d1["saved_conversation_id"])
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded["conversation"]["platform"], "voice_memo")
                self.assertIn("Two-minute planning voice memo", loaded["messages"][0]["content"])

            # Remaining budget $0.004 ($0.010 cap - $0.006 spent) cannot cover 120s worst-case $0.012 reservation
            tight_gw = ModelGatewayV2(monthly_budget_usd=0.010, kill_switch_fn=lambda: False)
            app2 = create_app(mode="local", data_dir=self.root / "data_cap2", gateway=tight_gw, legacy_platform_enabled=False)
            app2.state.runtime.audio_transport_fn = metered_openai_transport
            before_calls = calls["n"]
            with TestClient(app2) as client2:
                r_cap = client2.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("over-cap.wav", wav_2min, "audio/wav")},
                    data={"billed": "platform"},
                )
                self.assertEqual(r_cap.status_code, 422, r_cap.text)
                self.assertIn("budget cap", r_cap.json()["detail"].lower())
                self.assertEqual(calls["n"], before_calls, "Over-budget audio call must NOT reach provider")

    def test_low_bitrate_60kb_two_minute_whisper_fallback_blocked_by_cap(self):
        """A 60 KB, two-minute recording (both unverified compressed MP3 AND verified Ogg-Opus)
        with $0.010 remaining budget MUST fail closed before calling OpenAI / falling back to whisper-1 ($0.012)."""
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
                        "text": "Complete two-minute low-bitrate Whisper fallback transcript.",
                        "duration": 120.0,
                    },
                )

        unverified_60kb = b"ID3" + (b"\x00" * (60_000 - 3))
        verified_ogg_60kb = _make_ogg_opus_bytes(120.0, total_bytes=60_000)

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "plat-oai-key"}, clear=False):
            with patch("scia_api.audio_transcribe.httpx.Client", _FakeOpenAIClient):
                # 1. Nearly exhausted budget ($0.010): BOTH 60 KB recordings fail closed BEFORE calling OpenAI
                tight_gw = ModelGatewayV2(monthly_budget_usd=0.010, kill_switch_fn=lambda: False)
                app_tight = create_app(mode="local", data_dir=self.root / "data_fb_tight", gateway=tight_gw, legacy_platform_enabled=False)
                with TestClient(app_tight) as c_tight:
                    r_unv = c_tight.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("voice-60kb-2min.mp3", unverified_60kb, "audio/mpeg")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_unv.status_code, 422, r_unv.text)
                    self.assertIn("budget cap", r_unv.json()["detail"].lower())

                    r_ogg = c_tight.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("voice-60kb-2min.ogg", verified_ogg_60kb, "audio/ogg")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_ogg.status_code, 422, r_ogg.text)
                    self.assertIn("budget cap", r_ogg.json()["detail"].lower())
                    self.assertEqual(http_calls, [], "Neither 60 KB recording may bypass the $0.010 remaining budget cap")

                # 2. Budget $0.015 covers verified 120s Ogg-Opus ($0.012 reservation); fallback succeeds and settles $0.012
                ok_gw = ModelGatewayV2(monthly_budget_usd=0.015, kill_switch_fn=lambda: False)
                app_ok = create_app(mode="local", data_dir=self.root / "data_fb_ok", gateway=ok_gw, legacy_platform_enabled=False)
                with TestClient(app_ok) as c_ok:
                    r_ok = c_ok.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("voice-60kb-2min.ogg", verified_ogg_60kb, "audio/ogg")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_ok.status_code, 200, r_ok.text)
                    d_ok = r_ok.json()
                    self.assertEqual(http_calls, ["gpt-4o-mini-transcribe", "whisper-1"])
                    self.assertEqual(d_ok["model"], "whisper-1")
                    self.assertEqual(d_ok["cost_basis"], "provider_usage")
                    self.assertAlmostEqual(d_ok["cost_usd"], 0.012, places=6)
                    self.assertAlmostEqual(spend_ledger.month_total("platform")["cost_usd"], 0.012, places=6)

    def test_gemini_requires_explicit_stop_and_rejects_max_tokens_or_missing_finish_reason(self):
        """Gemini MUST explicitly certify finishReason=='STOP' before returning or saving a transcript.
        MAX_TOKENS, missing finishReason, empty string, and FINISH_REASON_UNSPECIFIED all fail closed
        without saving to the Library while accurately settling provider spend."""
        case_state: dict[str, object] = {"include_key": True, "reason": "MAX_TOKENS"}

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
                cand: dict[str, object] = {
                    "content": {"parts": [{"text": "Transcript text that must not be accepted without STOP."}]},
                }
                if case_state["include_key"]:
                    cand["finishReason"] = case_state["reason"]
                return _FakeResp(
                    200,
                    {
                        "candidates": [cand],
                        "usageMetadata": {"promptTokenCount": 2400, "candidatesTokenCount": 120},
                    },
                )

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "GEMINI_API_KEY": "plat-gem-key"}, clear=False):
            with patch("scia_api.audio_transcribe.httpx.Client", _FakeGeminiClient):
                gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
                app = create_app(mode="local", data_dir=self.root / "data_gem_strict", gateway=gw, legacy_platform_enabled=False)
                with TestClient(app) as client:
                    # 1. MAX_TOKENS -> 422, not saved
                    case_state.update({"include_key": True, "reason": "MAX_TOKENS"})
                    r_max = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo1.webm", b"OggS-audio", "audio/webm")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_max.status_code, 422, r_max.text)
                    self.assertIn("MAX_TOKENS", r_max.json()["detail"])

                    # 2. Missing finishReason key -> 422, not saved
                    case_state.update({"include_key": False, "reason": ""})
                    r_missing = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo2.webm", b"OggS-audio", "audio/webm")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_missing.status_code, 422, r_missing.text)
                    self.assertIn("MISSING", r_missing.json()["detail"])

                    # 3. Empty finishReason="" -> 422, not saved
                    case_state.update({"include_key": True, "reason": ""})
                    r_empty = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo3.webm", b"OggS-audio", "audio/webm")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_empty.status_code, 422, r_empty.text)
                    self.assertIn("MISSING", r_empty.json()["detail"])

                    # 4. FINISH_REASON_UNSPECIFIED -> 422, not saved
                    case_state.update({"include_key": True, "reason": "FINISH_REASON_UNSPECIFIED"})
                    r_unspec = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo4.webm", b"OggS-audio", "audio/webm")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_unspec.status_code, 422, r_unspec.text)
                    self.assertIn("FINISH_REASON_UNSPECIFIED", r_unspec.json()["detail"])

                    # None of the 4 uncertified responses were saved; real spend was settled with zero pending calls
                    self.assertEqual(app.state.runtime.repo.list_conversations("local", limit=10), [])
                    self.assertGreater(spend_ledger.month_total("platform")["cost_usd"], 0.0)
                    self.assertEqual(spend_ledger.pending_calls(), [])

                    # 5. Explicit STOP -> 200 and saved cleanly
                    case_state.update({"include_key": True, "reason": "STOP"})
                    r_ok = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo5.webm", b"OggS-audio", "audio/webm")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true", "title": "Certified Gemini Seed"},
                    )
                    self.assertEqual(r_ok.status_code, 200, r_ok.text)
                    self.assertTrue(r_ok.json()["saved_conversation_id"])
                    self.assertEqual(r_ok.json()["cost_basis"], "provider_usage")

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
                    files={"file": ("blocked.wav", _make_wav_bytes(2.0), "audio/wav")},
                    data={"billed": "platform"},
                )
                self.assertEqual(r.status_code, 422)
                self.assertIn("kill switch", r.json()["detail"].lower())

    def test_workspace_css_maintains_zero_important(self):
        css_text = (ROOT / "web" / "src" / "embed" / "agent-workspace.css").read_text(encoding="utf-8")
        self.assertNotIn("!important", css_text)


if __name__ == "__main__":
    unittest.main()
