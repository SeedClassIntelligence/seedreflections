"""Tests for lightweight API-backed Audio & Voice-to-Seed transcription:
- Strict billing mode isolation ('platform' vs 'own_key', no silent cross-billing)
- Frame-by-frame PCM WAV decoding & 8-minute ceiling on managed ('platform') calls so
  spending caps are mathematically enforced (no bitrate guesses or spoofed headers)
- Compressed formats (.mp3, .m4a, .webm, .ogg, .flac) fail closed on managed billing and
  work cleanly under 'own_key'
- OpenAI gpt-4o-mini-transcribe -> whisper-1 fallback cap verified on real decodable 2-min WAV
- Bounded upload reads (HTTP 413 fail-closed)
- Strict Gemini finishReason=='STOP' certification (rejecting MAX_TOKENS and missing/empty finishReason)
- Voice Seed archive import (transcript + audio SHA-256 hash)
"""
from __future__ import annotations

import io
import math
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
    MAX_MANAGED_AUDIO_SECONDS,
    decode_verified_wav_duration_seconds,
    detect_audio_mime,
    estimate_audio_reservation_usd,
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


def _make_decodable_pcm_wav(
    duration_seconds: float,
    sample_rate: int = 8000,
    freq_hz: float = 440.0,
    sampwidth: int = 1,
) -> bytes:
    """Synthesize a real, decodable PCM WAV recording (audible sine wave) via Python stdlib wave."""
    buf = io.BytesIO()
    nframes = int(round(duration_seconds * sample_rate))
    # Build one 1-second period and tile cleanly so 8-minute 16 kHz 16-bit WAVs generate in <20 ms
    one_sec = min(sample_rate, nframes)
    if sampwidth == 2:
        cycle = b"".join(
            struct.pack("<h", int(12000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)))
            for i in range(one_sec)
        )
    else:
        cycle = bytes(
            int(128 + 40 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
            for i in range(one_sec)
        )
    full_repeats, rem = divmod(nframes, one_sec)
    pcm = (cycle * full_repeats) + cycle[: rem * sampwidth]
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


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

    def test_detect_audio_mime_and_strict_pcm_wav_decoder(self):
        self.assertEqual(detect_audio_mime("memo.webm", "audio/webm;codecs=opus"), "audio/webm")
        self.assertEqual(detect_audio_mime("clip.webm", "video/webm"), "audio/webm")
        self.assertEqual(detect_audio_mime("note.m4a", None), "audio/mp4")
        self.assertEqual(detect_audio_mime("podcast.mp3", "audio/mp3"), "audio/mpeg")
        self.assertEqual(detect_audio_mime("recording.wav", "audio/x-wav"), "audio/wav")
        self.assertEqual(detect_audio_mime("voice.ogg", None), "audio/ogg")
        self.assertEqual(detect_audio_mime("studio.flac", None), "audio/flac")
        self.assertEqual(detect_audio_mime("notes.pdf", "application/pdf"), "")

        # Real decodable 30s PCM WAV -> exact 30.0s & exact $0.003 worst-case reservation
        wav_30s = _make_decodable_pcm_wav(30.0)
        self.assertAlmostEqual(decode_verified_wav_duration_seconds(wav_30s) or 0.0, 30.0, places=3)
        self.assertAlmostEqual(
            estimate_audio_reservation_usd("openai", "gpt-4o-mini-transcribe", 30.0),
            0.003,
            places=6,
        )

        # Truncated WAV (header claims 30s, payload cut in half) MUST be rejected (None)
        self.assertIsNone(decode_verified_wav_duration_seconds(wav_30s[: len(wav_30s) // 2]))

        # Spoofed WAV with trailing hidden data appended after RIFF chunk MUST be rejected (None)
        self.assertIsNone(decode_verified_wav_duration_seconds(wav_30s + b"HIDDEN_STREAM" * 100))

        # Hand-constructed Ogg/MP3 headers without real WAV PCM frames MUST be rejected (None)
        fake_ogg = b"OggS" + b"\x00\x02" + struct.pack("<q", 0) + b"\x00" * 13 + b"OpusHead" + b"\x00" * 100
        self.assertIsNone(decode_verified_wav_duration_seconds(fake_ogg))
        self.assertIsNone(decode_verified_wav_duration_seconds(b"ID3" + b"\x00" * 60_000))

    def test_managed_refuses_unverified_compressed_and_overlong_audio_while_own_key_allows_compressed(self):
        """Managed ('platform') calls fail closed on compressed/unverified formats and >8 min WAVs;
        'own_key' allows compressed audio directly on the user's own API account."""
        seen_calls: list[tuple[str, str]] = []

        def fake_transport(provider, model, api_key, filename, mime, raw):
            seen_calls.append((provider, filename))
            return {
                "transcript": "Compressed audio transcribed cleanly via own key.",
                "prompt_tokens": 500,
                "completion_tokens": 15,
                "duration_seconds": 45.0,
                "finish_reason": "STOP" if provider == "gemini" else "",
            }

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "plat-oai-key"}, clear=False):
            gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
            with patch.object(gw, "resolve_workspace_key", side_effect=lambda ws, p: "user-byok-oai" if p == "openai" else ""):
                app = create_app(mode="local", data_dir=self.root / "data_fmt", gateway=gw, legacy_platform_enabled=False)
                app.state.runtime.audio_transport_fn = fake_transport
                with TestClient(app) as client:
                    # 1. Compressed MP3 / Ogg / WebM on managed billing -> 422 fail-closed (never reaches provider)
                    for fname, payload, mime in (
                        ("compressed-60kb.mp3", b"ID3" + b"\x00" * 60_000, "audio/mpeg"),
                        ("compressed-60kb.ogg", b"OggS" + b"\x00" * 60_000, "audio/ogg"),
                        ("recording.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 4096, "audio/webm"),
                    ):
                        r = client.post(
                            "/api/v2/work/transcribe",
                            files={"file": (fname, payload, mime)},
                            data={"billed": "platform", "provider": "openai"},
                        )
                        self.assertEqual(r.status_code, 422, f"{fname}: {r.text}")
                        self.assertIn("PCM WAV", r.json()["detail"])

                    # 2. Valid decodable WAV exceeding MAX_MANAGED_AUDIO_SECONDS (540s = 9 min) -> 422 fail-closed
                    wav_9min = _make_decodable_pcm_wav(MAX_MANAGED_AUDIO_SECONDS + 60.0, sample_rate=4000)
                    r_long = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("nine-min.wav", wav_9min, "audio/wav")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_long.status_code, 422, r_long.text)
                    self.assertIn("capped at 8 minutes", r_long.json()["detail"])
                    self.assertEqual(seen_calls, [], "No refused managed call may reach provider")

                    # 3. Exact browser-format (16 kHz, mono, 16-bit PCM) WAV at the 8-minute (480s) limit
                    #    fits cleanly inside the 15 MiB upload cap (15,360,044 < 15,728,640) and succeeds!
                    wav_8min_browser = _make_decodable_pcm_wav(MAX_MANAGED_AUDIO_SECONDS, sample_rate=16000, sampwidth=2)
                    self.assertLessEqual(len(wav_8min_browser), MAX_AUDIO_BYTES)
                    self.assertAlmostEqual(decode_verified_wav_duration_seconds(wav_8min_browser) or 0.0, 480.0, places=3)
                    r_8min = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("browser-8min.wav", wav_8min_browser, "audio/wav")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_8min.status_code, 200, r_8min.text)
                    self.assertEqual(r_8min.json()["billed"], "platform")

                    # 4. Same 60 KB compressed MP3 under billed='own_key' succeeds cleanly ($0 platform spend)
                    r_own = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("compressed-60kb.mp3", b"ID3" + b"\x00" * 60_000, "audio/mpeg")},
                        data={"billed": "own_key", "provider": "openai"},
                    )
                    self.assertEqual(r_own.status_code, 200, r_own.text)
                    self.assertEqual(r_own.json()["billed"], "own_key")
                    self.assertEqual(r_own.json()["cost_usd"], 0.0)
                    self.assertEqual(seen_calls, [("openai", "browser-8min.wav"), ("openai", "compressed-60kb.mp3")])

    def test_billing_mode_strictly_isolates_platform_and_own_key_on_both_audio_routes(self):
        seen_keys: list[tuple[str, str]] = []

        def recording_transport(provider, model, api_key, filename, mime, raw):
            seen_keys.append((provider, api_key))
            return {
                "transcript": "Strictly respect the selected billing mode for every voice note.",
                "prompt_tokens": 1200,
                "completion_tokens": 25,
                "duration_seconds": 10.0 if provider == "openai" else None,
                "finish_reason": "STOP" if provider == "gemini" else "",
            }

        wav_10s = _make_decodable_pcm_wav(10.0)

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "GEMINI_API_KEY": "plat-gem-key"}, clear=False):
            gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
            app = create_app(mode="local", data_dir=self.root / "data_a", gateway=gw, legacy_platform_enabled=False)
            app.state.runtime.audio_transport_fn = recording_transport
            with TestClient(app) as client:
                r_own_t = client.post(
                    "/api/v2/work/transcribe",
                    files={"file": ("clip.wav", wav_10s, "audio/wav")},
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
                    files={"file": ("clip.wav", wav_10s, "audio/wav")},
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
                        files={"file": ("clip.wav", wav_10s, "audio/wav")},
                        data={"billed": "platform"},
                    )
                    self.assertEqual(r_plat_t.status_code, 422, r_plat_t.text)
                    self.assertIn("platform audio transcription is not configured", r_plat_t.json()["detail"].lower())

                    r_plat_a = client.post(
                        "/api/v2/work/extract-attachment",
                        files={"file": ("clip.wav", wav_10s, "audio/wav")},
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
                            files={"file": ("memo.wav", wav_10s, "audio/wav")},
                            data={"billed": "platform", "provider": "openai"},
                        )
                        self.assertEqual(r_both_plat.status_code, 200, r_both_plat.text)
                        self.assertEqual(r_both_plat.json()["billed"], "platform")
                        self.assertEqual(seen_keys[-1], ("openai", "plat-oai-key"))

    def test_usage_based_spend_settlement_and_whisper_fallback_cap_on_decodable_wav(self):
        """Real decodable 2-minute PCM WAV reserves exact $0.012 (covering whisper-1 fallback):
        - Blocked BEFORE calling OpenAI when only $0.010 remains on the monthly cap
        - Settles exact $0.012 on whisper-1 fallback when $0.015 is available
        - Saves transcript + SHA-256 hash into the Library cleanly."""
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
                        "text": "Complete two-minute decodable WAV Whisper fallback transcript.",
                        "duration": 120.0,
                    },
                )

        wav_2min = _make_decodable_pcm_wav(120.0, sample_rate=4000)
        self.assertAlmostEqual(decode_verified_wav_duration_seconds(wav_2min) or 0.0, 120.0, places=3)

        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "OPENAI_API_KEY": "plat-oai-key"}, clear=False):
            with patch("scia_api.audio_transcribe.httpx.Client", _FakeOpenAIClient):
                # 1. Nearly exhausted budget ($0.010): real 2-min WAV ($0.012 reservation) fails closed BEFORE OpenAI call
                tight_gw = ModelGatewayV2(monthly_budget_usd=0.010, kill_switch_fn=lambda: False)
                app_tight = create_app(mode="local", data_dir=self.root / "data_fb_tight", gateway=tight_gw, legacy_platform_enabled=False)
                with TestClient(app_tight) as c_tight:
                    r_block = c_tight.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("two-min.wav", wav_2min, "audio/wav")},
                        data={"billed": "platform", "provider": "openai"},
                    )
                    self.assertEqual(r_block.status_code, 422, r_block.text)
                    self.assertIn("budget cap", r_block.json()["detail"].lower())
                    self.assertEqual(http_calls, [], "Budget cap must block before OpenAI request/fallback")

                # 2. Sufficient budget ($0.015): 404 -> whisper-1 fallback succeeds, settles $0.012, and saves Voice Seed
                ok_gw = ModelGatewayV2(monthly_budget_usd=0.015, kill_switch_fn=lambda: False)
                app_ok = create_app(mode="local", data_dir=self.root / "data_fb_ok", gateway=ok_gw, legacy_platform_enabled=False)
                with TestClient(app_ok) as c_ok:
                    r_ok = c_ok.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("two-min.wav", wav_2min, "audio/wav")},
                        data={"billed": "platform", "provider": "openai", "save_as_source": "true", "title": "Decodable Two-Min Voice Seed"},
                    )
                    self.assertEqual(r_ok.status_code, 200, r_ok.text)
                    d_ok = r_ok.json()
                    self.assertEqual(http_calls, ["gpt-4o-mini-transcribe", "whisper-1"])
                    self.assertEqual(d_ok["model"], "whisper-1")
                    self.assertEqual(d_ok["cost_basis"], "provider_usage")
                    self.assertAlmostEqual(d_ok["cost_usd"], 0.012, places=6)
                    self.assertAlmostEqual(spend_ledger.month_total("platform")["cost_usd"], 0.012, places=6)
                    self.assertEqual(spend_ledger.pending_calls(), [])
                    self.assertTrue(d_ok["saved_conversation_id"])
                    self.assertEqual(len(d_ok["sha256"]), 64)

                    loaded = app_ok.state.runtime.repo.get_conversation("local", d_ok["saved_conversation_id"])
                    self.assertIsNotNone(loaded)
                    self.assertEqual(loaded["conversation"]["platform"], "voice_memo")
                    self.assertIn("Whisper fallback transcript", loaded["messages"][0]["content"])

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

        wav_15s = _make_decodable_pcm_wav(15.0)
        with patch.dict(os.environ, {**_CLEAR_AUDIO_ENV, "GEMINI_API_KEY": "plat-gem-key"}, clear=False):
            with patch("scia_api.audio_transcribe.httpx.Client", _FakeGeminiClient):
                gw = ModelGatewayV2(monthly_budget_usd=25.0, kill_switch_fn=lambda: False)
                app = create_app(mode="local", data_dir=self.root / "data_gem_strict", gateway=gw, legacy_platform_enabled=False)
                with TestClient(app) as client:
                    # 1. MAX_TOKENS -> 422, not saved
                    case_state.update({"include_key": True, "reason": "MAX_TOKENS"})
                    r_max = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo1.wav", wav_15s, "audio/wav")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_max.status_code, 422, r_max.text)
                    self.assertIn("MAX_TOKENS", r_max.json()["detail"])

                    # 2. Missing finishReason key -> 422, not saved
                    case_state.update({"include_key": False, "reason": ""})
                    r_missing = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo2.wav", wav_15s, "audio/wav")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_missing.status_code, 422, r_missing.text)
                    self.assertIn("MISSING", r_missing.json()["detail"])

                    # 3. Empty finishReason="" -> 422, not saved
                    case_state.update({"include_key": True, "reason": ""})
                    r_empty = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo3.wav", wav_15s, "audio/wav")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_empty.status_code, 422, r_empty.text)
                    self.assertIn("MISSING", r_empty.json()["detail"])

                    # 4. FINISH_REASON_UNSPECIFIED -> 422, not saved
                    case_state.update({"include_key": True, "reason": "FINISH_REASON_UNSPECIFIED"})
                    r_unspec = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo4.wav", wav_15s, "audio/wav")},
                        data={"billed": "platform", "provider": "gemini", "save_as_source": "true"},
                    )
                    self.assertEqual(r_unspec.status_code, 422, r_unspec.text)
                    self.assertIn("FINISH_REASON_UNSPECIFIED", r_unspec.json()["detail"])

                    self.assertEqual(app.state.runtime.repo.list_conversations("local", limit=10), [])
                    self.assertGreater(spend_ledger.month_total("platform")["cost_usd"], 0.0)
                    self.assertEqual(spend_ledger.pending_calls(), [])

                    # 5. Explicit STOP -> 200 and saved cleanly
                    case_state.update({"include_key": True, "reason": "STOP"})
                    r_ok = client.post(
                        "/api/v2/work/transcribe",
                        files={"file": ("memo5.wav", wav_15s, "audio/wav")},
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
                        files={"file": ("huge.wav", b"A" * 2048, "audio/wav")},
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
                    files={"file": ("blocked.wav", _make_decodable_pcm_wav(2.0), "audio/wav")},
                    data={"billed": "platform"},
                )
                self.assertEqual(r.status_code, 422)
                self.assertIn("kill switch", r.json()["detail"].lower())

    def test_workspace_css_maintains_zero_important(self):
        css_text = (ROOT / "web" / "src" / "embed" / "agent-workspace.css").read_text(encoding="utf-8")
        self.assertNotIn("!important", css_text)


if __name__ == "__main__":
    unittest.main()
