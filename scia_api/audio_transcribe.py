"""Lightweight API-backed Audio & Voice-to-Seed transcription for SeedReflections.

Zero local Whisper / PyTorch / ffmpeg Docker footprint: delegates speech-to-text
to the workspace's configured OpenAI or Google Gemini API (BYOK first, then
platform key), honoring the AI kill switch and spend ledger.
"""
from __future__ import annotations

import base64
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

import spend_ledger
from model_invoke import ModelCallError
from scia_api.model_gateway_v2 import ModelGatewayV2

MAX_AUDIO_BYTES = 15 * 1024 * 1024  # 15 MB per audio upload or voice clip

EXT_TO_AUDIO_MIME: dict[str, str] = {
    ".webm": "audio/webm",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
}

SUPPORTED_AUDIO_MIMES = frozenset({
    "audio/webm",
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/mp4",
    "audio/x-m4a",
    "audio/m4a",
    "audio/ogg",
    "audio/flac",
    "video/webm",  # Chrome MediaRecorder sometimes tags audio-only clips as video/webm
})

_CANONICAL_AUDIO_MIME = {
    "audio/mp3": "audio/mpeg",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "video/webm": "audio/webm",
}


@dataclass(frozen=True)
class TranscriptionResult:
    transcript: str
    provider: str
    model: str
    billed: str
    filename: str
    mime_type: str
    bytes_size: int
    sha256: str


# Optional test hook: (provider, model, api_key, filename, mime_type, raw_bytes) -> str
AudioTransportFn = Callable[[str, str, str, str, str, bytes], str]


def detect_audio_mime(filename: str, content_type: str | None = None) -> str:
    """Return canonical supported audio MIME type or '' if not a supported audio file."""
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct in SUPPORTED_AUDIO_MIMES:
        return _CANONICAL_AUDIO_MIME.get(ct, ct)
    ext = Path(filename or "").suffix.lower()
    return EXT_TO_AUDIO_MIME.get(ext, "")


def resolve_audio_provider(
    gateway: ModelGatewayV2,
    workspace_id: str,
    preferred_provider: str = "",
) -> tuple[str, str, str]:
    """Select (provider, api_key, billed) for audio transcription.

    Prefers workspace BYOK keys before platform keys. Only OpenAI and Gemini
    support native audio transcription without local Whisper/PyTorch weights.
    """
    pref = (preferred_provider or "").strip().lower()
    if pref == "google":
        pref = "gemini"

    order: list[str] = ["openai", "gemini"]
    if pref in {"openai", "gemini"}:
        order = [pref] + [p for p in order if p != pref]

    # 1. Workspace BYOK keys first
    for prov in order:
        key = gateway.resolve_workspace_key(workspace_id, prov)
        if key:
            return prov, key, "own_key"

    # 2. Server-configured platform keys
    for prov in order:
        key = gateway.resolve_platform_key(prov)
        if key:
            return prov, key, "platform"

    raise ModelCallError(
        "Audio transcription requires an OpenAI or Gemini API key in Settings -> AI Keys "
        "(or configured on the server). Local Whisper is intentionally omitted to keep deployments lightweight.",
        charge_unknown=False,
    )


def _transcribe_via_openai(api_key: str, filename: str, mime_type: str, raw: bytes) -> tuple[str, str]:
    base = (os.environ.get("OPENAI_API_BASE") or "https://api.openai.com").rstrip("/")
    url = base + ("/audio/transcriptions" if base.endswith("/v1") else "/v1/audio/transcriptions")
    headers = {"Authorization": f"Bearer {api_key}"}

    for model in ("gpt-4o-mini-transcribe", "whisper-1"):
        try:
            with httpx.Client(timeout=90.0) as client:
                resp = client.post(
                    url,
                    headers=headers,
                    data={"model": model, "response_format": "json"},
                    files={"file": (filename or "voice.webm", raw, mime_type)},
                )
        except httpx.ConnectError:
            raise ModelCallError("OpenAI audio transcription endpoint could not be reached.", charge_unknown=False) from None
        except httpx.TimeoutException:
            raise ModelCallError("OpenAI audio transcription timed out.", charge_unknown=True) from None

        if resp.status_code == 200:
            data = resp.json()
            text = str(data.get("text") or "").strip()
            if not text:
                raise ModelCallError("No speech was detected in the audio recording.", charge_unknown=False)
            return text, model
        if resp.status_code in {400, 404} and model == "gpt-4o-mini-transcribe":
            continue
        raise ModelCallError(f"OpenAI audio transcription returned HTTP {resp.status_code}.", charge_unknown=False)

    raise ModelCallError("Audio transcription failed across OpenAI transcription models.", charge_unknown=False)


def _transcribe_via_gemini(api_key: str, filename: str, mime_type: str, raw: bytes) -> tuple[str, str]:
    model = (os.environ.get("SEED_REFLECTIONS_GEMINI_AUDIO_MODEL") or "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "Transcribe this audio recording verbatim into clean, punctuated plain text. "
                            "Do not summarize, invent, or add commentary. Return ONLY the transcript text."
                        )
                    },
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(raw).decode("ascii"),
                        }
                    },
                ],
            }
        ],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 4096},
    }
    try:
        with httpx.Client(timeout=90.0) as client:
            resp = client.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
            )
    except httpx.ConnectError:
        raise ModelCallError("Gemini audio transcription endpoint could not be reached.", charge_unknown=False) from None
    except httpx.TimeoutException:
        raise ModelCallError("Gemini audio transcription timed out.", charge_unknown=True) from None

    if resp.status_code >= 400:
        raise ModelCallError(f"Gemini audio transcription returned HTTP {resp.status_code}.", charge_unknown=False)

    data = resp.json()
    parts: list[str] = []
    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            if part.get("text"):
                parts.append(str(part["text"]))
    text = "".join(parts).strip()
    if not text:
        raise ModelCallError("No speech was detected in the audio recording.", charge_unknown=False)
    return text, model


def transcribe_audio_bytes(
    gateway: ModelGatewayV2,
    workspace_id: str,
    raw: bytes,
    *,
    filename: str = "voice-note.webm",
    content_type: str | None = None,
    preferred_provider: str = "",
    transport_fn: AudioTransportFn | None = None,
) -> TranscriptionResult:
    """Validate audio bytes, enforce kill-switch/budget, and transcribe via OpenAI or Gemini."""
    if not raw:
        raise ModelCallError("Audio recording is empty.", charge_unknown=False)
    if len(raw) > MAX_AUDIO_BYTES:
        raise ModelCallError(
            f"Audio exceeds the {MAX_AUDIO_BYTES // (1024 * 1024)} MB transcription limit.",
            charge_unknown=False,
        )

    mime = detect_audio_mime(filename, content_type)
    if not mime:
        raise ModelCallError(
            f"Unsupported audio format '{content_type or Path(filename).suffix or 'unknown'}'. "
            "Use WEBM, MP3, WAV, M4A, OGG, or FLAC.",
            charge_unknown=False,
        )

    if gateway._kill_switch_fn():
        raise ModelCallError("Outbound AI calls are paused by the emergency kill switch.", charge_unknown=False)

    provider, api_key, billed = resolve_audio_provider(gateway, workspace_id, preferred_provider)
    call_id = spend_ledger.new_call_id()
    model_hint = "gpt-4o-mini-transcribe" if provider == "openai" else (os.environ.get("SEED_REFLECTIONS_GEMINI_AUDIO_MODEL") or "gemini-2.5-flash").strip()
    # Conservative reservation ($0.005 per MB, minimum $0.002) for platform-billed calls
    reserved_usd = round(max(0.002, (len(raw) / (1024 * 1024)) * 0.005), 6) if billed == "platform" else 0.0
    if billed == "platform" and reserved_usd > 0:
        if spend_ledger.has_unrecorded() and not spend_ledger.flush_held():
            raise ModelCallError("Platform AI spending ledger has unrecorded charges; managed calls are paused.", charge_unknown=False)
        if spend_ledger.pending_calls():
            raise ModelCallError("Platform AI spending ledger has unsettled pending calls; managed calls are paused.", charge_unknown=False)
        try:
            current = spend_ledger.month_total("platform")
        except Exception:
            raise ModelCallError("Platform AI spending ledger is unreadable; managed calls are paused.", charge_unknown=False) from None
        if gateway.monthly_budget_usd > 0 and (current["cost_usd"] + reserved_usd) > gateway.monthly_budget_usd:
            raise ModelCallError("Monthly platform AI budget cap reached. Connect your own API key in Settings to continue.", charge_unknown=False)
        try:
            spend_ledger.reserve(call_id, provider, model_hint, "voice_transcribe", reserved_usd)
        except Exception:
            raise ModelCallError("Could not reserve platform AI spend; call was not sent.", charge_unknown=False) from None

    digest = hashlib.sha256(raw).hexdigest()
    try:
        if transport_fn is not None:
            transcript = transport_fn(provider, model_hint, api_key, filename, mime, raw).strip()
            if not transcript:
                raise ModelCallError("No speech was detected in the audio recording.", charge_unknown=False)
            used_model = model_hint
        elif provider == "openai":
            transcript, used_model = _transcribe_via_openai(api_key, filename, mime, raw)
        else:
            transcript, used_model = _transcribe_via_gemini(api_key, filename, mime, raw)
    except ModelCallError as exc:
        if billed == "platform" and reserved_usd > 0:
            if exc.charge_unknown:
                spend_ledger.hold(provider, model_hint, 0, 0, reserved_usd, billed, "voice_transcribe", call_id=call_id)
            else:
                spend_ledger.settle(call_id, 0, 0, 0.0, provider=provider, model=model_hint, billed=billed, caller="voice_transcribe")
        raise
    except Exception:
        if billed == "platform" and reserved_usd > 0:
            spend_ledger.hold(provider, model_hint, 0, 0, reserved_usd, billed, "voice_transcribe", call_id=call_id)
        raise ModelCallError("Audio transcription failed unexpectedly.", charge_unknown=True) from None

    if billed == "platform" and reserved_usd > 0:
        spend_ledger.settle(
            call_id,
            max(1, len(raw) // 1024),
            max(1, len(transcript) // 4),
            reserved_usd,
            provider=provider,
            model=used_model,
            billed=billed,
            caller="voice_transcribe",
        )

    return TranscriptionResult(
        transcript=transcript,
        provider=provider,
        model=used_model,
        billed=billed,
        filename=filename or "voice-note.webm",
        mime_type=mime,
        bytes_size=len(raw),
        sha256=digest,
    )
