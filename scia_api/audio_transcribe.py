"""Lightweight API-backed Audio & Voice-to-Seed transcription for SeedReflections.

Zero local Whisper / PyTorch / ffmpeg Docker footprint: delegates speech-to-text
to OpenAI or Google Gemini strictly honoring the caller's chosen billing mode
('platform' managed keys vs 'own_key' workspace BYOK keys), the AI kill switch,
and usage-based spend ledger accounting.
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
from scia_api.model_gateway_v2 import ModelGatewayV2, estimate_cost_usd

MAX_AUDIO_BYTES = 15 * 1024 * 1024  # 15 MB per audio upload or voice clip

# Documented provider transcription pricing (USD)
# - OpenAI gpt-4o-mini-transcribe: ~$0.003/min (or token pricing $2.50/1M audio-in, $5.00/1M out)
# - OpenAI whisper-1: $0.006/min
# - Gemini 2.5 Flash: token-metered via usageMetadata + estimate_cost_usd("gemini", ...)
OPENAI_AUDIO_USD_PER_MIN: dict[str, float] = {
    "gpt-4o-mini-transcribe": 0.003,
    "whisper-1": 0.006,
}
OPENAI_TRANSCRIBE_TOKEN_RATES_PER_M: tuple[float, float] = (3.0, 5.0)

# Conservative minimum speech bitrate floor (8 kbps = 1,000 bytes/sec, e.g. low-bitrate Opus voice)
# used for pre-call budget reservation bounds and fallback upper-bound estimates so compressed
# long clips and whisper-1 fallbacks cannot exceed the monthly platform AI cap.
MIN_SPEECH_BYTES_PER_SEC = 1_000.0
GEMINI_TOKENS_PER_AUDIO_SEC = 32.0  # Google documented ~32 tokens/sec of audio input
GEMINI_MAX_OUTPUT_TOKENS = 16384    # Gemini 2.5 Flash supports up to 65k output tokens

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
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_seconds: float | None = None
    cost_usd: float = 0.0
    cost_basis: str = "own_key"  # "provider_usage" | "estimated_upper_bound" | "own_key"


# Optional test hook: (provider, model, api_key, filename, mime_type, raw_bytes) -> str | dict
AudioTransportFn = Callable[[str, str, str, str, str, bytes], str | dict[str, Any]]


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
    *,
    billed: str = "platform",
    preferred_provider: str = "",
) -> tuple[str, str, str]:
    """Select (provider, api_key, billed) strictly honoring the caller's billing mode.

    - billed == "own_key": inspects ONLY the workspace's saved BYOK keys (never platform keys).
    - billed == "platform": inspects ONLY server-configured platform keys (never user BYOK keys).
    """
    mode = (billed or "platform").strip().lower()
    if mode not in {"platform", "own_key"}:
        raise ModelCallError(f"Unsupported billing mode '{billed}'. Use 'platform' or 'own_key'.", charge_unknown=False)

    pref = (preferred_provider or "").strip().lower()
    if pref == "google":
        pref = "gemini"

    order: list[str] = ["openai", "gemini"]
    if pref in {"openai", "gemini"}:
        order = [pref] + [p for p in order if p != pref]

    if mode == "own_key":
        for prov in order:
            key = gateway.resolve_workspace_key(workspace_id, prov)
            if key:
                return prov, key, "own_key"
        raise ModelCallError(
            "Audio transcription is set to 'Use my own model account', but no OpenAI or Gemini API key "
            "is saved for this workspace. Add one in Settings -> AI Keys or switch to SeedReflections AI.",
            charge_unknown=False,
        )

    # mode == "platform": strictly server-configured platform keys only
    for prov in order:
        key = gateway.resolve_platform_key(prov)
        if key:
            return prov, key, "platform"
    raise ModelCallError(
        "SeedReflections platform audio transcription is not configured on this server. "
        "Switch to 'Use my own model account' with an OpenAI or Gemini key in Settings -> AI Keys.",
        charge_unknown=False,
    )


def estimate_audio_reservation_usd(provider: str, model: str, raw_bytes_len: int) -> float:
    """Compute a conservative worst-case USD reservation before sending an audio call.

    Uses an 8 kbps (1,000 bytes/sec) Opus voice floor AND the highest possible fallback model rate
    (e.g. whisper-1 at $0.006/min for OpenAI) so low-bitrate recordings and model fallbacks cannot
    exceed the monthly platform AI budget cap.
    """
    est_seconds = max(5.0, float(raw_bytes_len) / MIN_SPEECH_BYTES_PER_SEC)
    if provider == "openai":
        worst_case_per_min = max(OPENAI_AUDIO_USD_PER_MIN.values())
        return round(max(0.001, (est_seconds / 60.0) * worst_case_per_min), 6)
    # Gemini audio input (~32 tokens/sec) + conservative dense speech output (~8 tokens/sec)
    est_prompt_tokens = max(64, int(est_seconds * GEMINI_TOKENS_PER_AUDIO_SEC) + 64)
    est_output_tokens = max(64, int(est_seconds * 8.0))
    return round(max(0.0005, estimate_cost_usd("gemini", est_prompt_tokens, est_output_tokens)), 6)


def compute_audio_settlement(
    provider: str,
    model: str,
    raw_bytes_len: int,
    transcript: str,
    *,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    duration_seconds: float | None = None,
) -> tuple[float, int, int, str]:
    """Compute (cost_usd, prompt_tokens, completion_tokens, cost_basis) from provider usage when available."""
    if provider == "openai":
        if duration_seconds is not None and duration_seconds > 0:
            rate = OPENAI_AUDIO_USD_PER_MIN.get(model, max(OPENAI_AUDIO_USD_PER_MIN.values()))
            cost = round(max(0.0001, (float(duration_seconds) / 60.0) * rate), 6)
            return cost, prompt_tokens or int(duration_seconds), completion_tokens or max(1, len(transcript) // 4), "provider_usage"
        if prompt_tokens > 0 or completion_tokens > 0:
            in_rate, out_rate = OPENAI_TRANSCRIBE_TOKEN_RATES_PER_M
            cost = round(max(0.0001, (prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0), 6)
            return cost, prompt_tokens, completion_tokens, "provider_usage"
        # Fallback upper-bound if provider omitted usage/duration
        est_cost = estimate_audio_reservation_usd(provider, model, raw_bytes_len)
        return est_cost, max(1, int(raw_bytes_len // MIN_SPEECH_BYTES_PER_SEC)), max(1, len(transcript) // 4), "estimated_upper_bound"

    # Gemini
    if prompt_tokens > 0 or completion_tokens > 0:
        cost = round(max(0.00005, estimate_cost_usd("gemini", prompt_tokens, completion_tokens)), 6)
        return cost, prompt_tokens, completion_tokens, "provider_usage"
    est_cost = estimate_audio_reservation_usd(provider, model, raw_bytes_len)
    est_in = max(64, int((raw_bytes_len / MIN_SPEECH_BYTES_PER_SEC) * GEMINI_TOKENS_PER_AUDIO_SEC))
    est_out = max(1, len(transcript) // 4)
    return est_cost, est_in, est_out, "estimated_upper_bound"


def _transcribe_via_openai(api_key: str, filename: str, mime_type: str, raw: bytes) -> dict[str, Any]:
    base = (os.environ.get("OPENAI_API_BASE") or "https://api.openai.com").rstrip("/")
    url = base + ("/audio/transcriptions" if base.endswith("/v1") else "/v1/audio/transcriptions")
    headers = {"Authorization": f"Bearer {api_key}"}

    attempts = (
        ("gpt-4o-mini-transcribe", "json"),
        ("whisper-1", "verbose_json"),
    )
    for model, resp_fmt in attempts:
        try:
            with httpx.Client(timeout=90.0) as client:
                resp = client.post(
                    url,
                    headers=headers,
                    data={"model": model, "response_format": resp_fmt},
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
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            duration = data.get("duration")
            if duration is None and isinstance(usage.get("seconds"), (int, float)):
                duration = usage.get("seconds")
            return {
                "transcript": text,
                "model": model,
                "prompt_tokens": int(usage.get("input_tokens") or 0),
                "completion_tokens": int(usage.get("output_tokens") or 0),
                "duration_seconds": float(duration) if isinstance(duration, (int, float)) else None,
            }
        if resp.status_code in {400, 404} and model == "gpt-4o-mini-transcribe":
            continue
        raise ModelCallError(f"OpenAI audio transcription returned HTTP {resp.status_code}.", charge_unknown=False)

    raise ModelCallError("Audio transcription failed across OpenAI transcription models.", charge_unknown=False)


def _transcribe_via_gemini(api_key: str, filename: str, mime_type: str, raw: bytes) -> dict[str, Any]:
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
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS},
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
    candidates = data.get("candidates") or []
    parts: list[str] = []
    finish_reason = ""
    for cand in candidates:
        if not finish_reason and cand.get("finishReason"):
            finish_reason = str(cand.get("finishReason") or "").strip().upper()
        for part in (cand.get("content") or {}).get("parts") or []:
            if part.get("text"):
                parts.append(str(part["text"]))
    text = "".join(parts).strip()
    usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
    return {
        "transcript": text,
        "model": model,
        "prompt_tokens": int(usage.get("promptTokenCount") or 0),
        "completion_tokens": int(usage.get("candidatesTokenCount") or 0),
        "duration_seconds": None,
        "finish_reason": finish_reason,
    }


def transcribe_audio_bytes(
    gateway: ModelGatewayV2,
    workspace_id: str,
    raw: bytes,
    *,
    filename: str = "voice-note.webm",
    content_type: str | None = None,
    billed: str = "platform",
    preferred_provider: str = "",
    transport_fn: AudioTransportFn | None = None,
) -> TranscriptionResult:
    """Validate audio bytes, strictly enforce billing mode/kill-switch/budget, and transcribe."""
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

    provider, api_key, resolved_billed = resolve_audio_provider(
        gateway,
        workspace_id,
        billed=billed,
        preferred_provider=preferred_provider,
    )
    call_id = spend_ledger.new_call_id()
    model_hint = (
        "gpt-4o-mini-transcribe"
        if provider == "openai"
        else (os.environ.get("SEED_REFLECTIONS_GEMINI_AUDIO_MODEL") or "gemini-2.5-flash").strip()
    )
    reserved_usd = estimate_audio_reservation_usd(provider, model_hint, len(raw)) if resolved_billed == "platform" else 0.0
    if resolved_billed == "platform" and reserved_usd > 0:
        if spend_ledger.has_unrecorded() and not spend_ledger.flush_held():
            raise ModelCallError("Platform AI spending ledger has unrecorded charges; managed calls are paused.", charge_unknown=False)
        if spend_ledger.pending_calls():
            raise ModelCallError("Platform AI spending ledger has unsettled pending calls; managed calls are paused.", charge_unknown=False)
        try:
            current = spend_ledger.month_total("platform")
        except Exception:
            raise ModelCallError("Platform AI spending ledger is unreadable; managed calls are paused.", charge_unknown=False) from None
        if gateway.monthly_budget_usd > 0 and (current["cost_usd"] + reserved_usd) > gateway.monthly_budget_usd:
            raise ModelCallError(
                "Monthly platform AI budget cap reached. Switch to 'Use my own model account' in Settings to continue.",
                charge_unknown=False,
            )
        try:
            spend_ledger.reserve(call_id, provider, model_hint, "voice_transcribe", reserved_usd)
        except Exception:
            raise ModelCallError("Could not reserve platform AI spend; call was not sent.", charge_unknown=False) from None

    digest = hashlib.sha256(raw).hexdigest()
    try:
        if transport_fn is not None:
            raw_out = transport_fn(provider, model_hint, api_key, filename, mime, raw)
            if isinstance(raw_out, dict):
                out = {
                    "transcript": str(raw_out.get("transcript") or "").strip(),
                    "model": str(raw_out.get("model") or model_hint),
                    "prompt_tokens": int(raw_out.get("prompt_tokens") or 0),
                    "completion_tokens": int(raw_out.get("completion_tokens") or 0),
                    "duration_seconds": raw_out.get("duration_seconds"),
                    "finish_reason": str(raw_out.get("finish_reason") or "").strip().upper(),
                }
            else:
                out = {
                    "transcript": str(raw_out or "").strip(),
                    "model": model_hint,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "duration_seconds": None,
                    "finish_reason": "",
                }
        elif provider == "openai":
            out = _transcribe_via_openai(api_key, filename, mime, raw)
        else:
            out = _transcribe_via_gemini(api_key, filename, mime, raw)
    except ModelCallError as exc:
        if resolved_billed == "platform" and reserved_usd > 0:
            if exc.charge_unknown:
                spend_ledger.hold(provider, model_hint, 0, 0, reserved_usd, resolved_billed, "voice_transcribe", call_id=call_id)
            else:
                spend_ledger.settle(call_id, 0, 0, 0.0, provider=provider, model=model_hint, billed=resolved_billed, caller="voice_transcribe")
        raise
    except Exception:
        if resolved_billed == "platform" and reserved_usd > 0:
            spend_ledger.hold(provider, model_hint, 0, 0, reserved_usd, resolved_billed, "voice_transcribe", call_id=call_id)
        raise ModelCallError("Audio transcription failed unexpectedly.", charge_unknown=True) from None

    transcript = str(out.get("transcript") or "").strip()
    used_model = str(out.get("model") or model_hint)
    prompt_tokens = int(out.get("prompt_tokens") or 0)
    completion_tokens = int(out.get("completion_tokens") or 0)
    duration_seconds = out.get("duration_seconds")
    finish_reason = str(out.get("finish_reason") or "").strip().upper()

    if resolved_billed == "platform":
        settled_usd, settled_in, settled_out, cost_basis = compute_audio_settlement(
            provider,
            used_model,
            len(raw),
            transcript,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_seconds=duration_seconds,
        )
        try:
            spend_ledger.settle(
                call_id,
                settled_in,
                settled_out,
                settled_usd,
                provider=provider,
                model=used_model,
                billed=resolved_billed,
                caller="voice_transcribe",
            )
        except Exception:
            spend_ledger.hold(
                provider,
                used_model,
                settled_in,
                settled_out,
                settled_usd,
                resolved_billed,
                "voice_transcribe",
                call_id=call_id,
            )
    else:
        settled_usd = 0.0
        settled_in = prompt_tokens
        settled_out = completion_tokens
        cost_basis = "own_key"

    # Fail closed on truncated/incomplete provider transcripts AFTER settling real provider spend
    # so we never save a partial transcript as a complete source and never lose spend accounting.
    if finish_reason and finish_reason != "STOP":
        if finish_reason == "MAX_TOKENS":
            raise ModelCallError(
                "Audio transcription was incomplete because the model reached its output token limit "
                "(finishReason=MAX_TOKENS). Split the recording into shorter clips so the complete source is preserved.",
                charge_unknown=False,
            )
        raise ModelCallError(
            f"Audio transcription did not finish cleanly (finishReason={finish_reason}); partial output was not saved.",
            charge_unknown=False,
        )
    if not transcript:
        raise ModelCallError("No speech was detected in the audio recording.", charge_unknown=False)

    return TranscriptionResult(
        transcript=transcript,
        provider=provider,
        model=used_model,
        billed=resolved_billed,
        filename=filename or "voice-note.webm",
        mime_type=mime,
        bytes_size=len(raw),
        sha256=digest,
        prompt_tokens=settled_in,
        completion_tokens=settled_out,
        duration_seconds=float(duration_seconds) if isinstance(duration_seconds, (int, float)) else None,
        cost_usd=settled_usd,
        cost_basis=cost_basis,
    )
