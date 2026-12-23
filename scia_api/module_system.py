"""SCIA Standalone Module System + Conversation-Card LLM Classifier.

Implements the "Organize First, Extract Seeds / MI-MKH-MIKH-MIE On Demand" architecture
inside SeedReflections:
  1. Immutable SHA-256 deduplicated local Source Registry (`Platform -> Module Sets -> Project Modules`)
     at $0 LLM tokens, dropping conversational filler and quarantining owner-corrected drift turns.
  2. Compact ~1,200-char Conversation Cards (title + first 3 owner prompts + last 2 owner prompts
     + major headings) classified in paced, resumable LLM batches (10-12 cards/call) with SQLite
     checkpointing, HTTP 429 Retry-After backoff, Qwen3 `<think>` stripping, and ZERO silent regex
     fallback on LLM errors.
  3. 1-click Human Review controls (reassign session across Module Sets / merge Project Modules).
  4. On-demand token-budgeted Context Packets with exact `source_id:turn_id` references and
     `context_reduction_pct`, plus Portfolio Ask over the organized `core_ideal` registry.
  5. On-demand full-transcript 4-layer SCIA `MI / MKH / MIKH / MIE` dissection with strict verbatim
     quote verification, anti-premature-MIE guard, honest `scia_maturity_stage`, `next_watering_needed`,
     and private Qwen3 QLoRA training JSONL export.
  6. Per-provider saved config slots (`groq_qwen`, `openrouter`, `openai`, `anthropic`, `gemini`,
     `ollama`, `openai_compatible`) with encrypted keys via `secret_store` and live connection test.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import secret_store

# ---------------------------------------------------------------------------
# Canonical 10 Module Sets & 5 Value Tiers
# ---------------------------------------------------------------------------

CANONICAL_MODULE_SETS: list[dict[str, str]] = [
    {
        "slug": "scia",
        "name": "SCIA & Core AI Architecture",
        "description": (
            "SCIA, SRT1 / SRT-1, SeedFlow (43 methodologies), SeedReflections, SeedBridge, "
            "Seed Clipper, Bionetiks / Biznetiks, SION, Persona extraction, MI / MKH / MIKH / MIE, "
            "Original Seed Protocol, cognitive blueprints, and sovereign AI architecture."
        ),
    },
    {
        "slug": "software-and-platforms",
        "name": "Software & Platforms",
        "description": (
            "Non-SCIA software engineering, web apps, APIs, databases, scripts, coding debug, "
            "DevOps, Cloudflare/GitHub/server infrastructure, and standalone software builds."
        ),
    },
    {
        "slug": "digital-products-and-business",
        "name": "Digital Products & Business",
        "description": (
            "Digital product research, monetization, e-books/templates/courses, brand strategy, "
            "marketing, sales funnels, entrepreneurship, business formation, credit/finance strategy."
        ),
    },
    {
        "slug": "legal-and-litigation",
        "name": "Legal & Litigation",
        "description": (
            "Litigation, municipal/state/federal statutes (e.g. LVMC), court motions, pleadings, "
            "discovery, LegalTrigger, legal research, contracts, compliance, and regulatory enforcement."
        ),
    },
    {
        "slug": "civic-and-reentry",
        "name": "Civic & Reentry",
        "description": (
            "Civic initiatives, reentry proposals, community coalitions, nonprofits, ASG CDC / "
            "Whole Community Solutions (WCS), public programs, housing/workforce advocacy, and grants."
        ),
    },
    {
        "slug": "healthcare-and-wellness",
        "name": "Healthcare & Wellness",
        "description": (
            "Healthcare operations, clinical/medical platforms (e.g. PrimeCare), patient care, "
            "insurance/billing workflows, physical fitness, nutrition, and personal health."
        ),
    },
    {
        "slug": "education",
        "name": "Education & Learning",
        "description": (
            "Learning curricula, tutoring, study guides, certifications, teaching frameworks, "
            "and structured skill acquisition."
        ),
    },
    {
        "slug": "research",
        "name": "Research & Deep Analysis",
        "description": (
            "General scientific, technical, AI/ML theory (e.g. Neural Networks and LLMs), "
            "market/academic research, comparative investigations, and knowledge exploration."
        ),
    },
    {
        "slug": "client",
        "name": "Client Engagements",
        "description": (
            "Third-party client projects, consulting engagements, proposals, agency deliverables, "
            "and external stakeholder accounts."
        ),
    },
    {
        "slug": "personal-life-and-relationships",
        "name": "Personal Life & Relationships",
        "description": (
            "Personal life, family, dating/relationships, personal finances/errands, travel, "
            "cooking, faith/reflection, everyday questions, and casual non-work conversations."
        ),
    },
]

CANONICAL_MODULE_SET_SLUGS: frozenset[str] = frozenset(m["slug"] for m in CANONICAL_MODULE_SETS)

CANONICAL_VALUE_TIERS: tuple[str, ...] = (
    "CORE_PROJECT",
    "PRODUCT_IDEA",
    "RESEARCH",
    "PERSONAL_LIFE",
    "ONE_OFF_UTILITY",
)
CANONICAL_VALUE_TIER_SET: frozenset[str] = frozenset(CANONICAL_VALUE_TIERS)

DEFAULT_PROVIDER_SLOTS: dict[str, dict[str, str]] = {
    "groq_qwen": {
        "label": "Groq (Qwen3)",
        "provider_kind": "openai_compatible",
        "api_url": "https://api.groq.com/openai/v1",
        "model": "qwen/qwen3.8-27b",
    },
    "openrouter": {
        "label": "OpenRouter (Qwen 4 35B · ZDR)",
        "provider_kind": "openai_compatible",
        "api_url": "https://openrouter.ai/api/v1",
        "model": "qwen/qwen4-35b-a3b",
    },
    "openai": {
        "label": "OpenAI",
        "provider_kind": "openai",
        "api_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
    "gemini": {
        "label": "Google Gemini",
        "provider_kind": "gemini",
        "api_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-2.5-flash",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "provider_kind": "anthropic",
        "api_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-20250514",
    },
    "ollama": {
        "label": "Ollama (Local)",
        "provider_kind": "ollama",
        "api_url": "http://127.0.0.1:11434",
        "model": "qwen2.5:7b",
    },
    "openai_compatible": {
        "label": "Custom OpenAI-Compatible",
        "provider_kind": "openai_compatible",
        "api_url": "",
        "model": "",
    },
}

# ---------------------------------------------------------------------------
# Text Cleaning, Drift Quarantine & Qwen3-Safe JSON Parsing
# ---------------------------------------------------------------------------

CORRECTION_RE = re.compile(
    r"\b("
    r"no[,\s]+that'?s\s+(not|wrong)"
    r"|you\s+misunderstood"
    r"|you\s+flipped\s+the\s+script"
    r"|re-?correct\s+you"
    r"|stop\s+(separating|doing|treating|splitting|calling)"
    r"|that'?s\s+not\s+what\s+i\s+meant"
    r"|wrong\s+direction"
    r"|steered\s+wrong"
    r")\b",
    re.IGNORECASE,
)

FILLER_RE = re.compile(
    r"^(?:"
    r"(?:ok(?:ay)?|yes|yeah|yep|yup|no|nope|sure|thanks|thank you|cool|great|got it|go|proceed|continue|next|done|nice|alright|good|perfect|bet|k|ty)"
    r"[\s.!?,]*){1,3}$",
    re.IGNORECASE,
)

APOLOGY_PREFIX_RE = re.compile(
    r"^(?:i apologize|my apologies|sorry about that|you'?re right[,.]?\s*i apologize|certainly!|of course!|happy to help!)\b",
    re.IGNORECASE,
)

HEADING_LINE_RE = re.compile(r"^\s{0,3}#{1,3}\s+(.{3,110}?)\s*#*\s*$")

MIE_ACTION_EVIDENCE_RE = re.compile(
    r"\b(implemented|built|deployed|executed|tested|verified|passed|committed|script|endpoint|"
    r"migration|rollback|postcondition|deliverable|manifest|proof|pdf|json|file|database|pipeline|schema|run\s+command)\b",
    re.IGNORECASE,
)

SPEAKER_RE = re.compile(
    r"^\s*(?:\[(user|human|owner|assistant|ai|chatgpt|claude|gemini|system)\]|(user|human|owner|assistant|ai))\s*:\s*(.*)$",
    re.IGNORECASE,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _norm_ws(s: str) -> str:
    txt = (s or "").strip()
    txt = txt.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    txt = txt.replace("\u2014", "-").replace("\u2013", "-")
    # Strip paired markdown formatting (**bold**, __bold__, `code`) symmetrically on both source and quote
    # so exact word-for-word quotes are not falsely rejected for formatting tokens alone.
    txt = re.sub(r"\*\*([^*]+)\*\*", r"\1", txt)
    txt = re.sub(r"__([^_]+)__", r"\1", txt)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    return re.sub(r"\s+", " ", txt).lower()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def is_conversational_filler(text: str) -> bool:
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return True
    if len(t) <= 32 and FILLER_RE.match(t):
        return True
    return False


def parse_llm_json_safely(raw_content: str) -> Any:
    """Safely extracts JSON from Qwen3 / DeepSeek / OpenAI / Gemini / Ollama responses,
    stripping `<think>...</think>` blocks, markdown code fences, and surrounding prose."""
    if not isinstance(raw_content, str):
        raise ValueError("LLM response content is not a string")

    cleaned = raw_content.strip()
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    if "<think>" in cleaned.lower():
        idx = cleaned.lower().rfind("</think>")
        if idx != -1:
            cleaned = cleaned[idx + 8 :].strip()
        else:
            # Unclosed <think> — discard leading think tag up to first JSON bracket if present
            br = min((p for p in (cleaned.find("{"), cleaned.find("[")) if p != -1), default=-1)
            if br != -1:
                cleaned = cleaned[br:].strip()

    # Always try direct JSON parse BEFORE touching markdown fences (a valid JSON string
    # may contain embedded ```python ... ``` verbatim quotes).
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    if cleaned.startswith("```"):
        fence_match = re.match(r"^```(?:json)?\s*([\s\S]*?)```\s*$", cleaned, flags=re.IGNORECASE)
        if fence_match:
            inner = fence_match.group(1).strip()
            try:
                return json.loads(inner)
            except json.JSONDecodeError:
                cleaned = inner

    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = cleaned.find(open_ch)
        end = cleaned.rfind(close_ch)
        if start != -1 and end != -1 and end > start:
            candidate = cleaned[start : end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue

    # Last resort: fenced json block surrounded by prose
    fence_match = re.search(r"```json\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        try:
            return json.loads(fence_match.group(1).strip())
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Could not extract valid JSON from LLM response (preview: {cleaned[:200]!r})")


# ---------------------------------------------------------------------------
# Chronological Turn Reconstruction & Anti-Drift Quarantine
# ---------------------------------------------------------------------------

def reconstruct_conversation_turns(conv_obj: dict[str, Any]) -> tuple[str, str, list[dict[str, str]]]:
    """Reconstruct chronological active-branch turns from ChatGPT mapping, Claude, or normalized messages."""
    title = str(conv_obj.get("title") or conv_obj.get("name") or conv_obj.get("subject") or "Untitled Conversation").strip()
    turns: list[dict[str, str]] = []
    platform = str(conv_obj.get("platform") or conv_obj.get("source_platform") or "unknown").strip().lower()

    if isinstance(conv_obj.get("mapping"), dict):
        platform = "chatgpt"
        mapping = conv_obj["mapping"]
        ordered_nodes: list[dict[str, Any]] = []
        curr_id = conv_obj.get("current_node")
        if curr_id and curr_id in mapping:
            visited: set[str] = set()
            chain: list[dict[str, Any]] = []
            while curr_id and curr_id in mapping and curr_id not in visited:
                visited.add(curr_id)
                node = mapping[curr_id]
                chain.append(node)
                curr_id = node.get("parent")
            ordered_nodes = list(reversed(chain))
        else:
            def _node_ts(n: dict[str, Any]) -> float:
                msg = n.get("message") or {}
                t = msg.get("create_time")
                return float(t) if isinstance(t, (int, float)) else 0.0

            ordered_nodes = sorted(mapping.values(), key=_node_ts)

        idx = 0
        for node in ordered_nodes:
            msg = node.get("message")
            if not isinstance(msg, dict):
                continue
            role = str((msg.get("author") or {}).get("role") or "unknown").lower()
            if role not in ("user", "assistant", "human"):
                continue
            content_obj = msg.get("content") or {}
            ctype = str(content_obj.get("content_type") or "").lower()
            if ctype in ("thoughts", "reasoning_recap", "system_error"):
                continue
            parts = content_obj.get("parts") or []
            if isinstance(parts, list):
                text_pieces: list[str] = []
                for p in parts:
                    if isinstance(p, str) and p.strip():
                        text_pieces.append(p.strip())
                    elif isinstance(p, dict):
                        pt = p.get("text") or p.get("content") or ""
                        if isinstance(pt, str) and pt.strip():
                            text_pieces.append(pt.strip())
                text = "\n".join(text_pieces).strip()
            else:
                text = str(parts).strip()
            if not text and isinstance(content_obj.get("text"), str):
                text = content_obj["text"].strip()
            if text:
                idx += 1
                turns.append({
                    "turn_id": f"t{idx:03d}",
                    "speaker": "assistant" if role == "assistant" else "owner",
                    "text": text,
                })

    elif isinstance(conv_obj.get("chat_messages"), list):
        platform = "claude"
        idx = 0
        for m in conv_obj["chat_messages"]:
            if not isinstance(m, dict):
                continue
            role = str(m.get("sender") or m.get("role") or "unknown").lower()
            text = str(m.get("text") or "").strip()
            if not text and isinstance(m.get("content"), list):
                text = "\n".join(
                    str(block.get("text") or "")
                    for block in m["content"]
                    if isinstance(block, dict) and block.get("type") == "text"
                ).strip()
            if text:
                idx += 1
                turns.append({
                    "turn_id": f"t{idx:03d}",
                    "speaker": "assistant" if role in ("assistant", "ai", "model") else "owner",
                    "text": text,
                })

    elif isinstance(conv_obj.get("messages"), list):
        if platform == "unknown":
            platform = "generic"
        idx = 0
        for m in conv_obj["messages"]:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or m.get("sender") or "user").lower()
            content_val = m.get("content") if m.get("content") is not None else (m.get("text") or "")
            if isinstance(content_val, dict):
                content_val = content_val.get("text") or content_val.get("parts") or ""
            if isinstance(content_val, list):
                content_val = "\n".join(str(x) for x in content_val)
            text = str(content_val).strip()
            if text:
                idx += 1
                turns.append({
                    "turn_id": f"t{idx:03d}",
                    "speaker": "assistant" if role in ("assistant", "ai", "model", "chatgpt", "claude", "gemini") else "owner",
                    "text": text,
                })

    return title or "Untitled Conversation", platform, turns


def quarantine_drift_turns(turns: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    quarantined_ids: set[str] = set()
    drift_log: list[dict[str, Any]] = []
    for idx, t in enumerate(turns):
        if t.get("speaker") == "owner" and CORRECTION_RE.search(t.get("text", "")):
            for prev in reversed(turns[:idx]):
                if prev.get("speaker") == "assistant":
                    quarantined_ids.add(prev["turn_id"])
                    drift_log.append({
                        "status": "DRIFT_REJECTED_QUARANTINED",
                        "rejected_turn_id": prev["turn_id"],
                        "rejected_excerpt": prev["text"][:220],
                        "corrected_by_turn_id": t["turn_id"],
                        "owner_correction": t["text"][:260],
                    })
                    break
    surviving = [t for t in turns if t["turn_id"] not in quarantined_ids]
    return surviving, drift_log


def chunk_turns(turns: list[dict[str, str]], max_chars: int = 24000) -> list[list[dict[str, str]]]:
    if not turns:
        return []
    chunks: list[list[dict[str, str]]] = []
    curr: list[dict[str, str]] = []
    curr_len = 0
    for t in turns:
        t_len = len(t.get("text", "")) + 40
        if curr and curr_len + t_len > max_chars:
            chunks.append(curr)
            curr = []
            curr_len = 0
        if t_len > max_chars:
            width = max(1, max_chars - 40)
            for start in range(0, len(t["text"]), width):
                chunks.append([dict(t, text=t["text"][start:start + width], offset=start)])
        else:
            curr.append(t)
            curr_len += t_len
    if curr:
        chunks.append(curr)
    return chunks


# ---------------------------------------------------------------------------
# Compact Conversation Card Builder (~1,200 chars per conversation)
# ---------------------------------------------------------------------------

def build_conversation_card(
    conv_id: str,
    title: str,
    platform: str,
    turns: list[dict[str, str]],
    *,
    max_chars: int = 1200,
) -> tuple[str, int]:
    """Build a compact ~1,200-char Conversation Card:
    title + first 3 non-filler owner prompts + last 2 non-filler owner prompts + major headings.
    Returns (card_text, drift_quarantined_count).
    """
    surviving, drift_log = quarantine_drift_turns(turns)

    owner_prompts: list[str] = []
    headings: list[str] = []
    seen_headings: set[str] = set()

    for t in surviving:
        txt = (t.get("text") or "").strip()
        if not txt or is_conversational_filler(txt):
            continue
        if t.get("speaker") == "owner":
            owner_prompts.append(re.sub(r"\s+", " ", txt))
        else:
            # Skip pure apology opener lines when scanning headings
            for line in txt.splitlines():
                m = HEADING_LINE_RE.match(line)
                if m:
                    h = re.sub(r"\s+", " ", m.group(1)).strip()
                    hk = h.lower()
                    if h and len(h) >= 4 and hk not in seen_headings and not APOLOGY_PREFIX_RE.match(h):
                        seen_headings.add(hk)
                        headings.append(h)
                        if len(headings) >= 10:
                            break
        if len(headings) < 10 and t.get("speaker") == "owner":
            for line in txt.splitlines():
                m = HEADING_LINE_RE.match(line)
                if m:
                    h = re.sub(r"\s+", " ", m.group(1)).strip()
                    hk = h.lower()
                    if h and len(h) >= 4 and hk not in seen_headings:
                        seen_headings.add(hk)
                        headings.append(h)
                        if len(headings) >= 10:
                            break

    first_three = owner_prompts[:3]
    last_two = owner_prompts[-2:] if len(owner_prompts) > 3 else []
    # Deduplicate if overlap
    last_two_clean = [p for p in last_two if p not in first_three]

    parts: list[str] = [
        f"ID: {conv_id}",
        f"TITLE: {title[:120]}",
        f"PLATFORM: {platform} | TURNS: {len(surviving)}",
    ]
    if first_three:
        parts.append("OPENING OWNER PROMPTS:")
        for idx, p in enumerate(first_three, 1):
            parts.append(f"  {idx}. {p[:210]}")
    if last_two_clean:
        parts.append("CLOSING OWNER PROMPTS:")
        for idx, p in enumerate(last_two_clean, 1):
            parts.append(f"  {idx}. {p[:170]}")
    if headings:
        parts.append("MAJOR HEADINGS: " + " | ".join(h[:60] for h in headings[:8]))
    elif not first_three:
        # Fallback to first non-apology assistant snippet when conversation has only assistant text
        for t in surviving[:3]:
            raw = re.sub(r"\s+", " ", (t.get("text") or "").strip())
            if raw and not APOLOGY_PREFIX_RE.match(raw):
                parts.append("EXCERPT: " + raw[:300])
                break

    card = "\n".join(parts)
    if len(card) > max_chars:
        card = card[: max_chars - 3].rstrip() + "..."
    return card, len(drift_log)


# ---------------------------------------------------------------------------
# Unified LLM Client (Groq Qwen3 / OpenRouter / OpenAI / Gemini / Anthropic / Ollama)
# ZERO silent regex fallback — explicit 429 Retry-After backoff & clear error surfacing
# ---------------------------------------------------------------------------

class LLMCallError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, provider: str = "", model: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.provider = provider
        self.model = model


def _normalize_openai_chat_endpoint(api_url: str) -> str:
    base = (api_url or "https://api.openai.com/v1").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1") or "/openai/v1" in base:
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def _parse_duration_seconds(raw: str | None) -> float | None:
    if not raw:
        return None
    s = str(raw).strip().lower()
    try:
        return float(s)
    except ValueError:
        pass
    total = 0.0
    matched = False
    for val, unit in re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*(ms|s|m|h)", s):
        matched = True
        n = float(val)
        if unit == "ms":
            total += n / 1000.0
        elif unit == "s":
            total += n
        elif unit == "m":
            total += n * 60.0
        elif unit == "h":
            total += n * 3600.0
    return total if matched else None


def call_llm_raw(
    *,
    provider_kind: str,
    api_url: str,
    model: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.1,
    max_tokens: int = 4096,
    reasoning_effort: str | None = None,
    timeout_s: int = 120,
    max_retries: int = 6,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[str, dict[str, Any]]:
    """Call an LLM provider with explicit HTTP 429 Retry-After backoff.
    Raises LLMCallError on failure — NEVER falls back silently."""
    pkind = (provider_kind or "openai_compatible").strip().lower()
    m = (model or "").strip()
    key = (api_key or "").strip()

    if pkind == "ollama":
        base = (api_url or "http://127.0.0.1:11434").strip().rstrip("/")
        m = m or "qwen2.5:7b"
        body = json.dumps({
            "model": m,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": {"temperature": temperature},
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/api/chat",
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "SeedReflections-SMS/2.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = str((data.get("message") or {}).get("content") or "")
            return content, {"provider": "ollama", "model": m, "usage": {"prompt_tokens": data.get("prompt_eval_count", 0), "completion_tokens": data.get("eval_count", 0)}}
        except urllib.error.HTTPError as he:
            detail = he.read().decode("utf-8", errors="replace")[:320]
            raise LLMCallError(f"Ollama HTTP {he.code}: {detail}", status_code=he.code, provider="ollama", model=m) from None
        except Exception as exc:
            raise LLMCallError(f"Ollama error: {exc}", provider="ollama", model=m) from None

    if pkind == "gemini":
        if not key:
            raise LLMCallError("Gemini slot is missing an API key.", provider="gemini", model=m)
        m = m or "gemini-2.5-flash"
        base = (api_url or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
        url = f"{base}/models/{m}:generateContent?key={key}"
        payload = json.dumps({
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "SeedReflections-SMS/2.0"}, method="POST")
        for attempt in range(max_retries):
            try:
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                cands = data.get("candidates") or []
                parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                content = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                return content, {"provider": "gemini", "model": m, "usage": data.get("usageMetadata") or {}}
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="replace")[:320]
                if he.code in (429, 503) and attempt < max_retries - 1:
                    ra = he.headers.get("Retry-After") if he.headers else None
                    wait_s = min(30.0, float(ra)) if (ra and ra.replace(".", "", 1).isdigit()) else min(20.0, 2.5 * (attempt + 1))
                    sleep_fn(wait_s)
                    continue
                raise LLMCallError(f"Gemini HTTP {he.code}: {err_body}", status_code=he.code, provider="gemini", model=m) from None
            except Exception as exc:
                raise LLMCallError(f"Gemini error: {exc}", provider="gemini", model=m) from None

    if pkind == "anthropic":
        if not key:
            raise LLMCallError("Anthropic slot is missing an API key.", provider="anthropic", model=m)
        m = m or "claude-sonnet-4-20250514"
        base = (api_url or "https://api.anthropic.com/v1").strip().rstrip("/")
        url = base if base.endswith("/messages") else f"{base}/messages"
        payload = json.dumps({
            "model": m,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "User-Agent": "SeedReflections-SMS/2.0",
            },
            method="POST",
        )
        for attempt in range(max_retries):
            try:
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                blocks = data.get("content") or []
                content = "\n".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                return content, {"provider": "anthropic", "model": m, "usage": data.get("usage") or {}}
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="replace")[:320]
                if he.code in (429, 529, 503) and attempt < max_retries - 1:
                    ra = he.headers.get("Retry-After") if he.headers else None
                    wait_s = min(30.0, float(ra)) if (ra and ra.replace(".", "", 1).isdigit()) else min(20.0, 2.5 * (attempt + 1))
                    sleep_fn(wait_s)
                    continue
                raise LLMCallError(f"Anthropic HTTP {he.code}: {err_body}", status_code=he.code, provider="anthropic", model=m) from None
            except Exception as exc:
                raise LLMCallError(f"Anthropic error: {exc}", provider="anthropic", model=m) from None

    # Default: OpenAI / OpenAI-Compatible (Groq Qwen3, OpenRouter, OpenAI, custom endpoints)
    if not key:
        raise LLMCallError(f"Provider '{pkind}' slot is missing an API key.", provider=pkind, model=m)
    endpoint = _normalize_openai_chat_endpoint(api_url)
    m = m or "gpt-4o-mini"
    cur_max_tokens = int(max_tokens)
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
        "User-Agent": "SeedReflections-SMS/2.0",
    }
    if "openrouter.ai" in endpoint:
        headers["HTTP-Referer"] = "https://seedreflections.com"
        headers["X-Title"] = "SeedReflections"

    last_err: LLMCallError | None = None
    for attempt in range(max_retries):
        req_body: dict[str, Any] = {
            "model": m,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": cur_max_tokens,
        }
        if reasoning_effort and "groq.com" in endpoint and "qwen" in m.lower():
            req_body["reasoning_effort"] = reasoning_effort
        payload = json.dumps(req_body).encode("utf-8")
        req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw_hdrs = getattr(resp, "headers", None)
                hdrs = {k.lower(): v for k, v in (raw_hdrs.items() if raw_hdrs else [])}
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            msg_obj = (choices[0].get("message") or {}) if choices else {}
            content = str(msg_obj.get("content") or "")
            return content, {
                "provider": pkind,
                "model": m,
                "usage": data.get("usage") or {},
                "rate_limits": {
                    "remaining_tokens": hdrs.get("x-ratelimit-remaining-tokens"),
                    "reset_tokens_s": _parse_duration_seconds(hdrs.get("x-ratelimit-reset-tokens")),
                    "remaining_requests": hdrs.get("x-ratelimit-remaining-requests"),
                },
            }
        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="replace")[:450]
            last_err = LLMCallError(f"{pkind} HTTP {he.code} ({m}): {err_body}", status_code=he.code, provider=pkind, model=m)
            if he.code in (429, 502, 503, 504) and attempt < max_retries - 1:
                # If Groq OTPM says "Limit 1000, Requested 1188", clamp max_tokens cleanly below limit
                m_otpm = re.search(r"OTPM\):\s*Limit\s+(\d+),\s*Requested\s+(\d+)", err_body, re.IGNORECASE)
                if m_otpm:
                    otpm_lim = int(m_otpm.group(1))
                    if otpm_lim >= 300 and cur_max_tokens >= otpm_lim:
                        cur_max_tokens = max(256, otpm_lim - 120)
                ra = he.headers.get("Retry-After") if he.headers else None
                reset_tok = he.headers.get("x-ratelimit-reset-tokens") if he.headers else None
                ra_s = _parse_duration_seconds(ra)
                wait_s = ra_s if ra_s is not None else _parse_duration_seconds(reset_tok)
                if wait_s is None:
                    m_wait = re.search(r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*(ms|s)", err_body, re.IGNORECASE)
                    if m_wait:
                        num = float(m_wait.group(1))
                        wait_s = (num / 1000.0) if m_wait.group(2).lower() == "ms" else num
                if wait_s is not None:
                    wait_s = max(1.0, min(65.0, wait_s if ra_s is not None else (wait_s + 0.75)))
                elif m_otpm:
                    # Wait briefly after clamping max_tokens; if still 429 on next attempt, pace for rolling minute window
                    wait_s = 2.0 if attempt == 0 else min(62.0, 15.0 * attempt)
                else:
                    wait_s = min(45.0, 4.0 * (attempt + 1))
                sleep_fn(wait_s)
                continue
            raise last_err from None
        except Exception as exc:
            raise LLMCallError(f"{pkind} connection error ({m}): {exc}", provider=pkind, model=m) from None
    raise last_err or LLMCallError("Unknown LLM call failure", provider=pkind, model=m)


def call_llm_json(**kwargs: Any) -> tuple[Any, dict[str, Any]]:
    raw, meta = call_llm_raw(**kwargs)
    parsed = parse_llm_json_safely(raw)
    return parsed, meta


# ---------------------------------------------------------------------------
# Conversation-Card Batch Classifier Prompt & Validation
# ---------------------------------------------------------------------------

CLASSIFIER_SYSTEM_PROMPT = """You are the SeedReflections Standalone Module System Classifier.
Classify each Conversation Card below into the owner's exact Module Set hierarchy.

ALLOWED `module_set` SLUGS (use ONLY one of these exact 10 slugs):
1. "scia" — SCIA, SRT1 / SRT-1, SeedFlow (43 methodologies), SeedReflections, SeedBridge, Seed Clipper, Bionetiks / Biznetiks, SION, Persona extraction, MI / MKH / MIKH / MIE, Original Seed Protocol, sovereign AI architecture.
2. "software-and-platforms" — Non-SCIA software engineering, apps, websites, APIs, scripts, coding debug, DevOps, tooling.
3. "digital-products-and-business" — Digital product research, e-books/templates/courses, monetization, SaaS/content business, marketing, sales, brand strategy, entrepreneurship, credit/business finance.
4. "legal-and-litigation" — Court litigation, statutes/codes (e.g. LVMC 9.08.020), LegalTrigger, motions, discovery, pleadings, legal strategy, regulatory/court filings.
5. "civic-and-reentry" — Civic programs, reentry proposals, community coalitions, nonprofits, ASG CDC / Whole Community Solutions (WCS), housing/workforce programs, grants, public impact.
6. "healthcare-and-wellness" — Healthcare operations, medical/clinical care, PrimeCare, patient workflows, physical/mental health, fitness, nutrition.
7. "education" — Courses, tutoring, study guides, teaching, certifications, curricula.
8. "research" — General AI/ML/LLM technical study (e.g. "Neural Networks and LLMs"), scientific/academic/comparative research not tied to building a specific SCIA module.
9. "client" — Third-party client consulting work, agency deliverables, external client proposals.
10. "personal-life-and-relationships" — Personal life, relationships, family, dating, errands, personal shopping/travel/cooking, faith/personal reflection, everyday casual chats (NEVER put personal chats into work modules).

ALLOWED `value_tier` VALUES (exact match):
- "CORE_PROJECT" (major ongoing system/venture/initiative the owner is actively building)
- "PRODUCT_IDEA" (monetizable product, digital product, app/business concept)
- "RESEARCH" (deep technical, market, or domain investigation/learning)
- "PERSONAL_LIFE" (personal, family, relationship, health-personal, faith, everyday life)
- "ONE_OFF_UTILITY" (quick formatting, troubleshooting, one-off lookup, short utility request)

CRITICAL CLASSIFICATION RULES:
1. NEVER misroute "Digital Product Research", business ideas, or monetization into "legal-and-litigation" — they belong in "digital-products-and-business".
2. NEVER misroute "ASG CDC", "Whole Community Solutions (WCS)", or reentry/community coalition work into "legal-and-litigation" — they belong in "civic-and-reentry" with `project_module: "ASG CDC / WCS"` or `"Reentry Proposal"`.
3. NEVER misroute general AI/ML learning threads like "Neural Networks and LLMs" into "legal-and-litigation" — they belong in "research" (or "scia" ONLY if explicitly designing SCIA components).
4. UNIFY core SCIA threads under `module_set: "scia"` with clean named `project_module` values:
   - `"SCIA"` (general SCIA architecture, Persona Extraction, Original Seed Protocol)
   - `"SRT1"` (SRT1 / SRT-1 system integration, thread realignment, continuity)
   - `"SeedFlow"` (SeedFlow 43 methodologies, 3-phase filter)
   - `"MIKH"` (MI / MKH / MIKH / MIE frameworks, MIKH factory)
   - `"Bionetiks"` (Bionetiks / Biznetiks, 36 biological agents, BEGS, Body to Business methodology)
   - `"SeedReflections"` (SeedReflections app, SeedBridge, Seed Clipper, workspace)
   - `"SION"` (SION autonomous body / Sovereign Defense)
5. Keep actual litigation/statutes (e.g. "LVMC 9.08.020 Litigation Query") and "LegalTrigger" in `module_set: "legal-and-litigation"` (with `project_module: "LegalTrigger"` or `"LVMC Litigation"` / case name).
6. Keep casual personal/relationship/life chats strictly in `module_set: "personal-life-and-relationships"` with `value_tier: "PERSONAL_LIFE"`.
7. `core_ideal` MUST be 1 concise sentence (12–28 words) describing the actual idea, system, or goal being built/solved — NEVER paste a raw chat turn snippet or generic filler.

Return ONLY compact, single-line minified JSON (NO markdown fences, NO newlines/indentation, NO commentary) matching:
{"classifications":[{"conversation_id":"exact ID","module_set":"slug","project_module":"Project","core_ideal":"1 concise sentence.","value_tier":"CORE_PROJECT"}]}"""


def normalize_classification_item(item: dict[str, Any]) -> dict[str, str]:
    cid = str(item.get("conversation_id") or item.get("id") or "").strip()
    mset = str(item.get("module_set") or "").strip().lower().replace("_", "-")
    if mset not in CANONICAL_MODULE_SET_SLUGS:
        raise ValueError(f"Invalid module_set '{mset}' for conversation_id '{cid}'")
    tier = str(item.get("value_tier") or "").strip().upper()
    if tier not in CANONICAL_VALUE_TIER_SET:
        raise ValueError(f"Invalid value_tier '{tier}' for conversation_id '{cid}'")
    proj = re.sub(r"\s+", " ", str(item.get("project_module") or "").strip())[:80]
    if not proj:
        proj = mset.replace("-", " ").title()
    # Unify common SCIA spelling variants so threads never split across duplicate project names
    proj_low = proj.lower()
    if mset == "scia":
        if "srt-1" in proj_low or proj_low == "srt1" or "srt 1" in proj_low:
            proj = "SRT1"
        elif "biznetik" in proj_low or "bionetik" in proj_low:
            proj = "Bionetiks"
        elif "seedflow" in proj_low or "seed flow" in proj_low:
            proj = "SeedFlow"
        elif "seedreflection" in proj_low or "seed reflection" in proj_low or "seedbridge" in proj_low or "seed clipper" in proj_low:
            proj = "SeedReflections"
        elif proj_low in ("mikh", "mi/mkh/mikh", "mi/mkh/mikh/mie", "mikh factory"):
            proj = "MIKH"
        elif "persona" in proj_low and "scia" not in proj_low:
            proj = "SCIA Persona"
    elif mset == "civic-and-reentry":
        if "asg" in proj_low or "whole community" in proj_low or proj_low == "wcs":
            proj = "ASG CDC / WCS"
    elif mset == "legal-and-litigation":
        if "legaltrigger" in proj_low or "legal trigger" in proj_low:
            proj = "LegalTrigger"

    core_ideal = re.sub(r"\s+", " ", str(item.get("core_ideal") or "").strip())[:500]
    if not core_ideal:
        raise ValueError(f"Empty core_ideal returned for conversation_id '{cid}'")
    return {
        "conversation_id": cid,
        "module_set": mset,
        "project_module": proj,
        "core_ideal": core_ideal,
        "value_tier": tier,
    }


def classify_conversation_card_batch(
    cards: list[dict[str, str]],
    *,
    provider_kind: str,
    api_url: str,
    model: str,
    api_key: str,
    llm_caller: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, Any]]:
    """Classify a batch of 1-12 Conversation Cards in a single LLM call.
    Returns (verified_results, missing_or_invalid_errors, usage_meta).
    NEVER falls back to regex on LLM failure."""
    if not cards:
        return [], [], {}

    card_blocks = []
    expected_ids: list[str] = []
    for idx, c in enumerate(cards, 1):
        cid = str(c["conversation_id"])
        expected_ids.append(cid)
        card_blocks.append(f"=== CARD {idx} ===\n{c['card_text']}")

    user_prompt = (
        f"Classify ALL {len(cards)} Conversation Cards below. "
        f"Return exactly {len(cards)} entries in `classifications`, matching every exact `conversation_id`.\n\n"
        + "\n\n".join(card_blocks)
    )

    caller = llm_caller or call_llm_json
    is_groq = "groq.com" in (api_url or "").lower()
    # Groq free tier enforces 1,000 OTPM on qwen/qwen3.8-27b; disable <think> & use compact JSON within OTPM
    batch_max_tokens = min(940, max(520, 145 * len(cards) + 80)) if is_groq else 3600
    parsed, meta = caller(
        provider_kind=provider_kind,
        api_url=api_url,
        model=model,
        api_key=api_key,
        system_prompt=CLASSIFIER_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        temperature=0.1,
        max_tokens=batch_max_tokens,
        reasoning_effort="none" if is_groq else None,
        sleep_fn=sleep_fn,
    )

    if isinstance(parsed, dict) and isinstance(parsed.get("classifications"), list):
        raw_items = parsed["classifications"]
    elif isinstance(parsed, list):
        raw_items = parsed
    else:
        raise LLMCallError(
            f"Classifier JSON missing 'classifications' list (got {type(parsed).__name__})",
            provider=provider_kind,
            model=model,
        )

    expected_set = set(expected_ids)
    by_id: dict[str, dict[str, str]] = {}
    item_errors: list[dict[str, str]] = []

    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        cid = str(raw_item.get("conversation_id") or raw_item.get("id") or "").strip()
        if cid not in expected_set:
            continue
        try:
            norm = normalize_classification_item(raw_item)
            by_id[cid] = norm
        except ValueError as exc:
            item_errors.append({"conversation_id": cid, "error": str(exc)})

    for cid in expected_ids:
        if cid not in by_id and not any(e["conversation_id"] == cid for e in item_errors):
            item_errors.append({"conversation_id": cid, "error": "Model omitted this conversation_id from batch response."})

    ordered_results = [by_id[cid] for cid in expected_ids if cid in by_id]
    return ordered_results, item_errors, meta


# ---------------------------------------------------------------------------
# On-Demand SCIA 4-Layer (MI / MKH / MIKH / MIE) Dissector
# ---------------------------------------------------------------------------

def build_scia_4layer_prompt(
    title: str,
    chunk: list[dict[str, str]],
    drift_log: list[dict[str, Any]],
    *,
    compact: bool = False,
) -> str:
    compact_rule = (
        "5. COMPACT OUTPUT (STRICT — MUST FIT UNDER 750 TOKENS): Return ONLY single-line minified JSON (no markdown, no indentation, no commentary). "
        "Output EXACTLY 1 unified Seed for this chunk, at most 2 concise entries per populated layer (statement <= 18 words), "
        "and exact character-for-character verbatim quotes (20-100 chars, single continuous span from ONE turn, NO ellipses '...', NO triple-backticks):\n"
        if compact
        else "5. Return ONLY a single valid JSON object with key `seeds` (no markdown, no explanation). "
        "Copy each `verbatim_quote` character-for-character from a SINGLE continuous span inside ONE turn (never use '...' or paraphrase):\n"
    )
    return (
        "You are the SCIA In-Seed Reflection Dissector (MI -> MKH -> MIKH -> MIE).\n"
        "Analyze the chronological conversation turns below and organize them into UNIFIED Planted Seeds.\n\n"
        "STRICT RULES:\n"
        "1. UNIFY — DO NOT FRAGMENT INTO BULLETS: Combine related discussion of the same core idea/project into ONE unified Seed (typically 1-5 distinct Seeds per conversation, NEVER 30 bullet fragments).\n"
        "2. OWNERSHIP: All surviving turns belong to the Seed Owner. Never include anything from QUARANTINED_DRIFT in active layers.\n"
        "3. DISSECT EACH SEED INTO 4 INTERLOCKING LAYERS (ZERO FILLER):\n"
        "   - MI (Intelligence): Core principles, goals, distinctions, criteria, risk/anti-pattern guardrails.\n"
        "   - MKH (Know-How): Concrete steps, procedures, methods, skills, tools, architectures.\n"
        "   - MIKH (Interlocked Competence): Rules linking MI judgment/constraints to MKH actions, conditional branches, conflict handling.\n"
        "   - MIE (Intelligent Execution / Actual Done): ONLY concrete executable targets, runnable artifacts, deliverables, rollback, or postcondition verification criteria ACTUALLY PRESENT in the text. NEVER stretch a wish into MIE — leave MIE as [] when dormant!\n"
        "4. STRICT VERBATIM GROUNDING: Every item in MI/MKH/MIKH/MIE MUST carry an exact `verbatim_quote` copied word-for-word from the turns (15-200 chars), plus `turn_id`.\n"
        f"{compact_rule}"
        '{"seeds":[{"title":"...","description":"1-3 sentence root intent","status":"planted|growing|bloomed|wilted",'
        '"origin_turn_id":"t001","origin_verbatim_quote":"...",'
        '"MI":[{"statement":"...","turn_id":"t001","verbatim_quote":"..."}],'
        '"MKH":[...],"MIKH":[...],"MIE":[...],"next_watering_needed":["..."]}]}\n\n'
        f"CONVERSATION TITLE: {title}\n"
        f"QUARANTINED_DRIFT (DO NOT INCLUDE IN ACTIVE LAYERS):\n{json.dumps(drift_log, ensure_ascii=False)}\n\n"
        f"SURVIVING_TURNS:\n{json.dumps(chunk, ensure_ascii=False)}"
    )


def verify_and_normalize_4layer_seeds(
    raw_parsed: Any,
    surviving_turns: list[dict[str, str]],
    drift_log: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if isinstance(raw_parsed, dict):
        raw_list = raw_parsed.get("seeds") if isinstance(raw_parsed.get("seeds"), list) else [raw_parsed]
    elif isinstance(raw_parsed, list):
        raw_list = raw_parsed
    else:
        return [], {"error": "LLM returned unexpected JSON root type"}

    turn_text_map = {t["turn_id"]: _norm_ws(t.get("text", "")) for t in surviving_turns}
    full_norm = "\n".join(turn_text_map.values())
    quarantined_norms = [_norm_ws(d.get("rejected_excerpt", "")) for d in drift_log if len(d.get("rejected_excerpt", "")) > 20]

    total_entries = 0
    grounded_entries = 0
    rejected_entries = 0
    normalized_seeds: list[dict[str, Any]] = []

    for item in raw_list:
        if not isinstance(item, dict) or not (item.get("title") or item.get("description")):
            continue
        layers_out: dict[str, dict[str, Any]] = {}
        seen_quotes_across_layers: set[str] = set()

        for lname in ("MI", "MKH", "MIKH", "MIE"):
            raw_entries = item.get(lname) or []
            kept: list[dict[str, Any]] = []
            if isinstance(raw_entries, list):
                for ent in raw_entries:
                    if not isinstance(ent, dict):
                        continue
                    total_entries += 1
                    q = str(ent.get("verbatim_quote") or "").strip()
                    qn = _norm_ws(q)
                    tid = str(ent.get("turn_id") or "")
                    if qn and any(qn in qt or qt in qn for qt in quarantined_norms):
                        rejected_entries += 1
                        continue
                    grounded = False
                    resolved_tid = tid
                    if qn:
                        if tid and qn in turn_text_map.get(tid, ""):
                            grounded = True
                        elif qn in full_norm:
                            grounded = True
                            for candidate_tid, candidate_txt in turn_text_map.items():
                                if qn in candidate_txt:
                                    resolved_tid = candidate_tid
                                    break
                    if not grounded:
                        rejected_entries += 1
                        continue
                    if lname in ("MKH", "MIKH", "MIE") and qn in seen_quotes_across_layers:
                        rejected_entries += 1
                        continue
                    if lname == "MIE" and not MIE_ACTION_EVIDENCE_RE.search(q + " " + str(ent.get("statement", ""))):
                        rejected_entries += 1
                        continue
                    seen_quotes_across_layers.add(qn)
                    grounded_entries += 1
                    kept.append({
                        "statement": str(ent.get("statement") or q),
                        "turn_id": resolved_tid,
                        "verbatim_quote": q,
                        "grounding_verified": True,
                    })
            layers_out[lname] = {
                "status": "POPULATED_FROM_SEED" if kept else "DORMANT_NEEDS_WATERING",
                "entries": kept,
            }

        has_mi = bool(layers_out["MI"]["entries"])
        has_mkh = bool(layers_out["MKH"]["entries"])
        has_mikh = bool(layers_out["MIKH"]["entries"])
        has_mie = bool(layers_out["MIE"]["entries"])
        distinct_turns_used = {
            e["turn_id"] for l in layers_out.values() for e in l["entries"] if e.get("turn_id")
        }

        if has_mi and has_mkh and has_mikh and has_mie and len(distinct_turns_used) >= 2:
            maturity = "EXECUTABLE_MIE_CANDIDATE"
        elif has_mi and has_mkh and has_mikh:
            maturity = "INTERLOCKED_MIKH"
        elif has_mi and has_mkh:
            maturity = "UNFOLDING_MKH"
        else:
            maturity = "PLANTED_MI"

        next_watering = list(item.get("next_watering_needed") or [])
        if not has_mie and not any("MIE" in str(w) for w in next_watering):
            next_watering.append("MIE: Define concrete executable deliverables, postconditions, and rollback criteria.")

        normalized_seeds.append({
            "title": str(item.get("title") or item.get("description", "")[:80]).strip(),
            "description": str(item.get("description") or item.get("title", "")).strip(),
            "status": str(item.get("status") or "planted").lower(),
            "origin_turn_id": str(item.get("origin_turn_id") or ""),
            "origin_verbatim_quote": str(item.get("origin_verbatim_quote") or ""),
            "scia_maturity_stage": maturity,
            "scia_4layer_profile": layers_out,
            "next_watering_needed": next_watering,
            "drift_correction_log": drift_log,
        })

    stats = {
        "total_layer_entries": total_entries,
        "verified_grounded_entries": grounded_entries,
        "rejected_entries": rejected_entries,
        "grounding_rate_pct": round((grounded_entries / total_entries) * 100.0, 2) if total_entries else 100.0,
        "drift_quarantined": len(drift_log),
    }
    return normalized_seeds, stats


def _title_tokens(text: str) -> set[str]:
    stop = {"the", "and", "for", "with", "into", "from", "that", "this", "model", "framework", "system", "plan"}
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in stop}


def merge_4layer_seeds(chunk_seeds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge multi-chunk seeds belonging to the same idea/project into unified 4-layer Seeds."""
    merged: list[dict[str, Any]] = []
    for seed in chunk_seeds:
        title_key = re.sub(r"[^a-z0-9]+", " ", (seed.get("title") or "").lower()).strip()
        toks = _title_tokens(seed.get("title") or "")
        match: dict[str, Any] | None = None
        for existing in merged:
            ex_key = re.sub(r"[^a-z0-9]+", " ", (existing.get("title") or "").lower()).strip()
            ex_toks = _title_tokens(existing.get("title") or "")
            if title_key and ex_key and (title_key == ex_key or title_key in ex_key or ex_key in title_key):
                match = existing
                break
            if toks and ex_toks:
                overlap = len(toks & ex_toks) / max(1, min(len(toks), len(ex_toks)))
                if overlap >= 0.6:
                    match = existing
                    break

        if match is None:
            merged.append(json.loads(json.dumps(seed, ensure_ascii=False)))
            continue

        # Merge layers without duplicating verbatim quotes across layers
        seen_quotes = {
            _norm_ws(e.get("verbatim_quote", ""))
            for l in (match.get("scia_4layer_profile") or {}).values()
            for e in (l.get("entries") or [])
            if e.get("verbatim_quote")
        }
        prof = match.setdefault("scia_4layer_profile", {})
        for lname in ("MI", "MKH", "MIKH", "MIE"):
            dest_entries = prof.setdefault(lname, {"status": "DORMANT_NEEDS_WATERING", "entries": []}).setdefault("entries", [])
            src_entries = ((seed.get("scia_4layer_profile") or {}).get(lname) or {}).get("entries") or []
            for ent in src_entries:
                qn = _norm_ws(ent.get("verbatim_quote", ""))
                if not qn or qn in seen_quotes:
                    continue
                seen_quotes.add(qn)
                dest_entries.append(ent)
            prof[lname]["status"] = "POPULATED_FROM_SEED" if dest_entries else "DORMANT_NEEDS_WATERING"

        has_mi = bool(prof["MI"]["entries"])
        has_mkh = bool(prof["MKH"]["entries"])
        has_mikh = bool(prof["MIKH"]["entries"])
        has_mie = bool(prof["MIE"]["entries"])
        distinct_turns = {
            e.get("turn_id")
            for l in prof.values()
            for e in (l.get("entries") or [])
            if e.get("turn_id")
        }
        if has_mi and has_mkh and has_mikh and has_mie and len(distinct_turns) >= 2:
            match["scia_maturity_stage"] = "EXECUTABLE_MIE_CANDIDATE"
        elif has_mi and has_mkh and has_mikh:
            match["scia_maturity_stage"] = "INTERLOCKED_MIKH"
        elif has_mi and has_mkh:
            match["scia_maturity_stage"] = "UNFOLDING_MKH"
        else:
            match["scia_maturity_stage"] = "PLANTED_MI"

        # Merge next_watering_needed cleanly
        existing_w = list(match.get("next_watering_needed") or [])
        for w in seed.get("next_watering_needed") or []:
            if w and w not in existing_w:
                existing_w.append(w)
        if has_mie:
            existing_w = [w for w in existing_w if not str(w).startswith("MIE: Define concrete executable")]
        match["next_watering_needed"] = existing_w[:8]

        # Aggregate grounding stats
        ms = match.setdefault("grounding_stats", {})
        ss = seed.get("grounding_stats") or {}
        ms["total_layer_entries"] = int(ms.get("total_layer_entries") or 0) + int(ss.get("total_layer_entries") or 0)
        ms["verified_grounded_entries"] = int(ms.get("verified_grounded_entries") or 0) + int(ss.get("verified_grounded_entries") or 0)
        ms["rejected_entries"] = int(ms.get("rejected_entries") or 0) + int(ss.get("rejected_entries") or 0)
        tot = ms["total_layer_entries"]
        ms["grounding_rate_pct"] = round((ms["verified_grounded_entries"] / tot) * 100.0, 2) if tot else 100.0
        ms["chunks_merged"] = int(ms.get("chunks_merged") or 1) + 1
    return merged


# ---------------------------------------------------------------------------
# SQLite-Backed Workspace-Isolated Standalone Module System Store & Worker
# ---------------------------------------------------------------------------

class ModuleSystemStore:
    """Persistent, workspace-isolated SQLite store for Module Sets, Conversation Cards,
    resumable LLM classification jobs, on-demand 4-layer dissections, and provider slots."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._active_events: dict[str, threading.Event] = {}
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sms_module_sets (
                    slug TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    sort_order INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS sms_sessions (
                    workspace_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    title TEXT NOT NULL,
                    turn_count INTEGER NOT NULL DEFAULT 0,
                    char_count INTEGER NOT NULL DEFAULT 0,
                    drift_quarantined_count INTEGER NOT NULL DEFAULT 0,
                    card_text TEXT NOT NULL,
                    module_set TEXT NOT NULL DEFAULT '',
                    project_module TEXT NOT NULL DEFAULT '',
                    core_ideal TEXT NOT NULL DEFAULT '',
                    value_tier TEXT NOT NULL DEFAULT '',
                    classification_status TEXT NOT NULL DEFAULT 'pending',
                    classification_error TEXT NOT NULL DEFAULT '',
                    classified_model TEXT NOT NULL DEFAULT '',
                    classified_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (workspace_id, conversation_id)
                );
                CREATE INDEX IF NOT EXISTS idx_sms_sessions_ws_set ON sms_sessions(workspace_id, module_set);
                CREATE INDEX IF NOT EXISTS idx_sms_sessions_ws_proj ON sms_sessions(workspace_id, project_module);
                CREATE INDEX IF NOT EXISTS idx_sms_sessions_ws_status ON sms_sessions(workspace_id, classification_status);

                CREATE TABLE IF NOT EXISTS sms_classification_jobs (
                    job_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total_count INTEGER NOT NULL DEFAULT 0,
                    processed_count INTEGER NOT NULL DEFAULT 0,
                    classified_count INTEGER NOT NULL DEFAULT 0,
                    error_count INTEGER NOT NULL DEFAULT 0,
                    batch_size INTEGER NOT NULL DEFAULT 10,
                    provider_slot TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    errors_json TEXT NOT NULL DEFAULT '[]',
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_sms_jobs_ws ON sms_classification_jobs(workspace_id, started_at DESC);

                CREATE TABLE IF NOT EXISTS sms_dissections (
                    dissection_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    module_set TEXT NOT NULL DEFAULT '',
                    project_module TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'planted',
                    scia_maturity_stage TEXT NOT NULL DEFAULT 'PLANTED_MI',
                    scia_4layer_profile_json TEXT NOT NULL,
                    next_watering_needed_json TEXT NOT NULL DEFAULT '[]',
                    drift_correction_log_json TEXT NOT NULL DEFAULT '[]',
                    grounding_stats_json TEXT NOT NULL DEFAULT '{}',
                    model_used TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sms_dissections_ws ON sms_dissections(workspace_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_sms_dissections_conv ON sms_dissections(workspace_id, conversation_id);

                CREATE TABLE IF NOT EXISTS sms_provider_slots (
                    workspace_id TEXT NOT NULL,
                    slot TEXT NOT NULL,
                    provider_kind TEXT NOT NULL,
                    api_url TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (workspace_id, slot)
                );
                """
            )
            for idx, m in enumerate(CANONICAL_MODULE_SETS):
                conn.execute(
                    """INSERT OR REPLACE INTO sms_module_sets(slug, name, description, sort_order)
                       VALUES (?, ?, ?, ?)""",
                    (m["slug"], m["name"], m["description"], idx),
                )

    # ---- Per-Provider Saved Config Slots ---------------------------------

    def _cred_key(self, slot: str) -> str:
        return f"sms_slot:{slot}"

    def list_provider_slots(self, workspace_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sms_provider_slots WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchall()
        saved_map = {str(r["slot"]): dict(r) for r in rows}
        active_slot = ""
        slots_out: list[dict[str, Any]] = []
        for slot_key, defaults in DEFAULT_PROVIDER_SLOTS.items():
            saved = saved_map.get(slot_key) or {}
            if saved.get("is_active"):
                active_slot = slot_key
            cred_status = secret_store.credential_status(workspace_id, self._cred_key(slot_key))
            # Also check legacy direct provider credential key if slot key isn't set yet
            if not cred_status.get("credential_configured") and slot_key in ("openai", "gemini", "anthropic", "openrouter"):
                cred_status = secret_store.credential_status(workspace_id, slot_key)
            env_map = {
                "groq_qwen": "GROQ_API_KEY",
                "openrouter": "OPENROUTER_API_KEY",
                "openai": "OPENAI_API_KEY",
                "gemini": "GEMINI_API_KEY",
                "anthropic": "ANTHROPIC_API_KEY",
            }
            env_ready = bool(env_map.get(slot_key) and (os.environ.get(env_map[slot_key]) or "").strip())
            slots_out.append({
                "slot": slot_key,
                "label": defaults["label"],
                "provider_kind": str(saved.get("provider_kind") or defaults["provider_kind"]),
                "api_url": str(saved.get("api_url") if saved.get("api_url") is not None else defaults["api_url"]),
                "model": str(saved.get("model") if saved.get("model") is not None else defaults["model"]),
                "is_active": bool(saved.get("is_active")),
                "credential_configured": bool(cred_status.get("credential_configured")) or env_ready,
                "key_source": "saved" if cred_status.get("credential_configured") else ("server_env" if env_ready else "none"),
                "key_hint": cred_status.get("key_hint") or ("server env" if env_ready else ""),
                "updated_at": str(saved.get("updated_at") or ""),
            })
        if not active_slot:
            active_slot = "openrouter" if (os.environ.get("OPENROUTER_API_KEY") or "").strip() else "groq_qwen"
        return {"active_slot": active_slot, "slots": slots_out}

    def save_provider_slot(
        self,
        workspace_id: str,
        slot: str,
        *,
        api_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        provider_kind: str | None = None,
        set_active: bool = True,
        temporary_key: bool = False,
    ) -> dict[str, Any]:
        slot_norm = str(slot or "").strip().lower()
        if slot_norm not in DEFAULT_PROVIDER_SLOTS:
            raise ValueError(f"Unsupported provider slot '{slot_norm}'. Allowed: {', '.join(DEFAULT_PROVIDER_SLOTS)}")
        defaults = DEFAULT_PROVIDER_SLOTS[slot_norm]
        now = _utc_now()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM sms_provider_slots WHERE workspace_id = ? AND slot = ?",
                (workspace_id, slot_norm),
            ).fetchone()
            final_url = (api_url if api_url is not None else (existing["api_url"] if existing else defaults["api_url"])).strip()
            final_model = (model if model is not None else (existing["model"] if existing else defaults["model"])).strip()
            final_kind = (provider_kind if provider_kind is not None else (existing["provider_kind"] if existing else defaults["provider_kind"])).strip()
            if set_active:
                conn.execute("UPDATE sms_provider_slots SET is_active = 0 WHERE workspace_id = ?", (workspace_id,))
            conn.execute(
                """INSERT INTO sms_provider_slots(workspace_id, slot, provider_kind, api_url, model, is_active, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(workspace_id, slot) DO UPDATE SET
                     provider_kind = excluded.provider_kind,
                     api_url = excluded.api_url,
                     model = excluded.model,
                     is_active = excluded.is_active,
                     updated_at = excluded.updated_at""",
                (workspace_id, slot_norm, final_kind, final_url, final_model, 1 if set_active else (int(existing["is_active"]) if existing else 0), now),
            )
        if api_key is not None and api_key.strip():
            secret_store.set_credential(workspace_id, self._cred_key(slot_norm), api_key.strip(), temporary=temporary_key)
        return self.list_provider_slots(workspace_id)

    def resolve_slot_config(self, workspace_id: str, slot: str | None = None) -> dict[str, str]:
        data = self.list_provider_slots(workspace_id)
        chosen = (slot or "").strip().lower() or data["active_slot"]
        if chosen not in DEFAULT_PROVIDER_SLOTS:
            raise ValueError(f"Unknown provider slot '{chosen}'")
        slot_meta = next(s for s in data["slots"] if s["slot"] == chosen)
        key = secret_store.get_credential(workspace_id, self._cred_key(chosen)) or ""
        if not key and chosen in ("openai", "gemini", "anthropic", "openrouter"):
            key = secret_store.get_credential(workspace_id, chosen) or ""
        if not key:
            env_fallbacks = {
                "groq_qwen": "GROQ_API_KEY",
                "openrouter": "OPENROUTER_API_KEY",
                "openai": "OPENAI_API_KEY",
                "gemini": "GEMINI_API_KEY",
                "anthropic": "ANTHROPIC_API_KEY",
            }
            env_name = env_fallbacks.get(chosen)
            if env_name:
                key = (os.environ.get(env_name) or "").strip()
        return {
            "slot": chosen,
            "provider_kind": slot_meta["provider_kind"],
            "api_url": slot_meta["api_url"],
            "model": slot_meta["model"],
            "api_key": key,
        }

    def test_provider_slot(
        self,
        workspace_id: str,
        slot: str | None = None,
        *,
        override_url: str | None = None,
        override_model: str | None = None,
        override_key: str | None = None,
        llm_caller: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        cfg = self.resolve_slot_config(workspace_id, slot)
        url = (override_url if override_url is not None else cfg["api_url"]).strip()
        model = (override_model if override_model is not None else cfg["model"]).strip()
        key = (override_key if override_key is not None and override_key.strip() else cfg["api_key"]).strip()
        t0 = time.monotonic()
        try:
            caller = llm_caller or call_llm_json
            parsed, meta = caller(
                provider_kind=cfg["provider_kind"],
                api_url=url,
                model=model,
                api_key=key,
                system_prompt="Return ONLY valid JSON: {\"ok\": true, \"pong\": \"ready\"}",
                user_prompt="Reply with JSON {\"ok\": true, \"pong\": \"ready\"}.",
                temperature=0.0,
                max_tokens=128,
                timeout_s=25,
                max_retries=2,
            )
            ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": True,
                "slot": cfg["slot"],
                "provider_kind": cfg["provider_kind"],
                "api_url": url,
                "model": meta.get("model") or model,
                "latency_ms": ms,
                "response": parsed,
            }
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "slot": cfg["slot"],
                "provider_kind": cfg["provider_kind"],
                "api_url": url,
                "model": model,
                "latency_ms": ms,
                "error": str(exc),
            }

    # ---- Step 1-4: Local Immutable SHA-256 Registry & Card Generation ($0) -

    def upsert_session_card(
        self,
        workspace_id: str,
        *,
        conversation_id: str,
        platform: str,
        title: str,
        turns: list[dict[str, str]],
        force_rebuild_card: bool = False,
    ) -> dict[str, Any]:
        """Archive conversation card locally at $0 tokens (idempotent by SHA-256; never overwrites manual/classified tags)."""
        card_text, drift_cnt = build_conversation_card(conversation_id, title, platform, turns)
        raw_concat = "\n".join(f"{t.get('speaker','')}:{t.get('text','')}" for t in turns)
        digest = _sha256(f"{platform}|{title}|{raw_concat}")
        char_count = sum(len(t.get("text") or "") for t in turns)
        now = _utc_now()

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT source_sha256, classification_status FROM sms_sessions WHERE workspace_id = ? AND conversation_id = ?",
                (workspace_id, conversation_id),
            ).fetchone()
            if existing:
                if existing["source_sha256"] == digest and not force_rebuild_card:
                    return {"conversation_id": conversation_id, "action": "unchanged"}
                # Refresh card text/counts while preserving manual overrides (or existing classification if unchanged)
                next_status = existing["classification_status"]
                if existing["source_sha256"] != digest and next_status != "manual":
                    next_status = "pending"
                conn.execute(
                    """UPDATE sms_sessions
                       SET source_sha256 = ?, platform = ?, title = ?, turn_count = ?, char_count = ?,
                           drift_quarantined_count = ?, card_text = ?, classification_status = ?, updated_at = ?
                       WHERE workspace_id = ? AND conversation_id = ?""",
                    (digest, platform, title, len(turns), char_count, drift_cnt, card_text, next_status, now, workspace_id, conversation_id),
                )
                return {"conversation_id": conversation_id, "action": "updated"}

            conn.execute(
                """INSERT INTO sms_sessions(
                       workspace_id, conversation_id, source_sha256, platform, title,
                       turn_count, char_count, drift_quarantined_count, card_text,
                       classification_status, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                (workspace_id, conversation_id, digest, platform, title, len(turns), char_count, drift_cnt, card_text, now, now),
            )
            return {"conversation_id": conversation_id, "action": "inserted"}

    def sync_from_archive(self, runtime: Any, workspace_id: str, *, limit: int = 10000) -> dict[str, Any]:
        """Populate local Module System session cards directly from SeedReflections archive ($0 LLM tokens)."""
        from scia_api import archive_bridge

        inserted = 0
        updated = 0
        unchanged = 0
        total_chars = 0
        for conv in archive_bridge._iter_all_conversations(runtime, workspace_id):
            cid = str(conv.get("id") or conv.get("conversation_id") or "").strip()
            if not cid:
                continue
            detail = archive_bridge.get_conversation(runtime, workspace_id, cid)
            if not detail:
                continue
            conv_meta = detail.get("conversation") if isinstance(detail.get("conversation"), dict) else detail
            title, platform, turns = reconstruct_conversation_turns({
                "title": conv_meta.get("title") or conv.get("title") or "Untitled",
                "platform": conv_meta.get("platform") or conv.get("platform") or "generic",
                "messages": detail.get("messages") or [],
            })
            if not turns:
                continue
            res = self.upsert_session_card(
                workspace_id,
                conversation_id=cid,
                platform=platform,
                title=title,
                turns=turns,
            )
            total_chars += sum(len(t.get("text") or "") for t in turns)
            if res["action"] == "inserted":
                inserted += 1
            elif res["action"] == "updated":
                updated += 1
            else:
                unchanged += 1
            if (inserted + updated + unchanged) >= limit:
                break

        return {
            "synced_total": inserted + updated + unchanged,
            "inserted": inserted,
            "updated": updated,
            "unchanged": unchanged,
            "total_archive_chars": total_chars,
        }

    # ---- Step 2: Paced, Resumable Batched Conversation-Card LLM Classifier -

    def run_classification_sync(
        self,
        workspace_id: str,
        *,
        provider_slot: str | None = None,
        batch_size: int = 10,
        limit: int | None = None,
        resume_failed_only: bool = False,
        force_reclassify: bool = False,
        conversation_ids: list[str] | None = None,
        inter_batch_delay_s: float = 0.6,
        override_config: dict[str, str] | None = None,
        llm_caller: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
        pause_event: threading.Event | None = None,
        job_id: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> dict[str, Any]:
        """Run paced, SQLite-checkpointed batched LLM classification over Conversation Cards.
        ZERO silent regex fallback on LLM error — every error is logged & resumable."""
        cfg = override_config or self.resolve_slot_config(workspace_id, provider_slot)
        bsize = max(1, min(int(batch_size or 10), 12))
        is_groq = "groq.com" in (cfg.get("api_url") or "").lower()
        # Keep Groq free-tier batches <= 5 cards when live-calling so compact JSON never truncates under 1,000 OTPM
        if is_groq and llm_caller is None and bsize > 5:
            bsize = 5

        with self._lock, self._connect() as conn:
            params: list[Any] = [workspace_id]
            clauses = ["workspace_id = ?"]
            if conversation_ids:
                placeholders = ",".join("?" for _ in conversation_ids)
                clauses.append(f"conversation_id IN ({placeholders})")
                params.extend(conversation_ids)
            elif resume_failed_only:
                clauses.append("classification_status = 'error'")
            elif not force_reclassify:
                clauses.append("classification_status IN ('pending', 'error')")
            else:
                clauses.append("classification_status != 'manual'")

            sql = f"SELECT conversation_id, title, platform, card_text FROM sms_sessions WHERE {' AND '.join(clauses)} ORDER BY created_at ASC, conversation_id ASC"
            if limit is not None and limit > 0:
                sql += f" LIMIT {int(limit)}"
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

        jid = job_id or f"cls_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO sms_classification_jobs(
                       job_id, workspace_id, status, total_count, processed_count, classified_count,
                       error_count, batch_size, provider_slot, model, last_error, errors_json,
                       started_at, updated_at, finished_at
                   ) VALUES (?, ?, 'running', ?, 0, 0, 0, ?, ?, ?, '', '[]', ?, ?, '')""",
                (jid, workspace_id, len(rows), bsize, cfg.get("slot") or "", cfg.get("model") or "", now, now),
            )

        processed = 0
        classified = 0
        errors_count = 0
        errors_log: list[dict[str, str]] = []
        paused = False

        for start in range(0, len(rows), bsize):
            if pause_event is not None and pause_event.is_set():
                paused = True
                break
            batch = rows[start : start + bsize]
            try:
                results, item_errs, _meta = classify_conversation_card_batch(
                    batch,
                    provider_kind=cfg["provider_kind"],
                    api_url=cfg["api_url"],
                    model=cfg["model"],
                    api_key=cfg["api_key"],
                    llm_caller=llm_caller,
                    sleep_fn=sleep_fn,
                )
                ts = _utc_now()
                with self._lock, self._connect() as conn:
                    for item in results:
                        conn.execute(
                            """UPDATE sms_sessions
                               SET module_set = ?, project_module = ?, core_ideal = ?, value_tier = ?,
                                   classification_status = 'classified', classification_error = '',
                                   classified_model = ?, classified_at = ?, updated_at = ?
                               WHERE workspace_id = ? AND conversation_id = ? AND classification_status != 'manual'""",
                            (
                                item["module_set"],
                                item["project_module"],
                                item["core_ideal"],
                                item["value_tier"],
                                cfg.get("model") or "",
                                ts,
                                ts,
                                workspace_id,
                                item["conversation_id"],
                            ),
                        )
                        classified += 1
                    for err in item_errs:
                        conn.execute(
                            """UPDATE sms_sessions
                               SET classification_status = 'error', classification_error = ?, updated_at = ?
                               WHERE workspace_id = ? AND conversation_id = ? AND classification_status != 'manual'""",
                            (err["error"][:500], ts, workspace_id, err["conversation_id"]),
                        )
                        errors_count += 1
                        errors_log.append(err)
            except Exception as exc:
                err_msg = str(exc)
                ts = _utc_now()
                with self._lock, self._connect() as conn:
                    for b_row in batch:
                        conn.execute(
                            """UPDATE sms_sessions
                               SET classification_status = 'error', classification_error = ?, updated_at = ?
                               WHERE workspace_id = ? AND conversation_id = ? AND classification_status != 'manual'""",
                            (err_msg[:500], ts, workspace_id, b_row["conversation_id"]),
                        )
                        errors_count += 1
                errors_log.append({
                    "batch_start": str(start),
                    "batch_size": str(len(batch)),
                    "error": err_msg[:500],
                })

            processed += len(batch)
            with self._lock, self._connect() as conn:
                conn.execute(
                    """UPDATE sms_classification_jobs
                       SET processed_count = ?, classified_count = ?, error_count = ?,
                           last_error = ?, errors_json = ?, updated_at = ?
                       WHERE job_id = ?""",
                    (
                        processed,
                        classified,
                        errors_count,
                        errors_log[-1]["error"] if errors_log else "",
                        json.dumps(errors_log[-50:], ensure_ascii=False),
                        _utc_now(),
                        jid,
                    ),
                )

            if inter_batch_delay_s > 0 and (start + bsize) < len(rows):
                dyn_wait = float(inter_batch_delay_s)
                if is_groq:
                    # 5 compact cards ~= 360-420 output tokens -> ~28s pacing stays cleanly inside 1,000 OTPM!
                    dyn_wait = max(dyn_wait, 28.0 if bsize >= 5 else 15.0)
                sleep_fn(dyn_wait)

        final_status = (
            "paused"
            if paused
            else ("completed_with_errors" if errors_count > 0 else "completed")
        )
        done_ts = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """UPDATE sms_classification_jobs
                   SET status = ?, processed_count = ?, classified_count = ?, error_count = ?,
                       last_error = ?, errors_json = ?, updated_at = ?, finished_at = ?
                   WHERE job_id = ?""",
                (
                    final_status,
                    processed,
                    classified,
                    errors_count,
                    errors_log[-1]["error"] if errors_log else "",
                    json.dumps(errors_log[-50:], ensure_ascii=False),
                    done_ts,
                    "" if paused else done_ts,
                    jid,
                ),
            )
        return self.get_job_status(workspace_id, jid)

    def start_classification_background(
        self,
        workspace_id: str,
        *,
        provider_slot: str | None = None,
        batch_size: int = 10,
        limit: int | None = None,
        resume_failed_only: bool = False,
        force_reclassify: bool = False,
        conversation_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Launch paced classification in a background daemon thread with pause/resume support."""
        # Validate provider config upfront so missing keys fail fast with clear error
        cfg = self.resolve_slot_config(workspace_id, provider_slot)
        if cfg["provider_kind"] != "ollama" and not cfg["api_key"]:
            raise ValueError(
                f"Provider slot '{cfg['slot']}' has no API key saved. Save a key in Settings -> AI Provider Slots and click Test Connection first."
            )

        with self._lock:
            existing_ev = self._active_events.get(workspace_id)
            if existing_ev is not None and not existing_ev.is_set():
                latest = self.get_latest_job_status(workspace_id)
                if latest and latest.get("status") == "running":
                    return latest

            jid = f"cls_{uuid.uuid4().hex[:12]}"
            pause_ev = threading.Event()
            self._active_events[workspace_id] = pause_ev
            now = _utc_now()
            with self._connect() as conn:
                conn.execute(
                    """INSERT INTO sms_classification_jobs(
                           job_id, workspace_id, status, total_count, processed_count, classified_count,
                           error_count, batch_size, provider_slot, model, last_error, errors_json,
                           started_at, updated_at, finished_at
                       ) VALUES (?, ?, 'queued', 0, 0, 0, 0, ?, ?, ?, '', '[]', ?, ?, '')""",
                    (jid, workspace_id, max(1, min(int(batch_size or 10), 12)), cfg["slot"], cfg["model"], now, now),
                )

        def _worker() -> None:
            try:
                self.run_classification_sync(
                    workspace_id,
                    provider_slot=provider_slot,
                    batch_size=batch_size,
                    limit=limit,
                    resume_failed_only=resume_failed_only,
                    force_reclassify=force_reclassify,
                    conversation_ids=conversation_ids,
                    override_config=cfg,
                    pause_event=pause_ev,
                    job_id=jid,
                )
            finally:
                with self._lock:
                    if self._active_events.get(workspace_id) is pause_ev:
                        self._active_events.pop(workspace_id, None)

        th = threading.Thread(target=_worker, name=f"sms-classify-{jid}", daemon=True)
        th.start()
        return self.get_job_status(workspace_id, jid)

    def pause_classification(self, workspace_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._active_events.get(workspace_id)
            if ev is not None:
                ev.set()
        latest = self.get_latest_job_status(workspace_id)
        return {"pausing": ev is not None, "job": latest}

    def get_job_status(self, workspace_id: str, job_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sms_classification_jobs WHERE workspace_id = ? AND job_id = ?",
                (workspace_id, job_id),
            ).fetchone()
        if not row:
            return {}
        d = dict(row)
        try:
            d["errors"] = json.loads(d.pop("errors_json") or "[]")
        except Exception:
            d["errors"] = []
        return d

    def get_latest_job_status(self, workspace_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT job_id FROM sms_classification_jobs WHERE workspace_id = ? ORDER BY started_at DESC LIMIT 1",
                (workspace_id,),
            ).fetchone()
        if not row:
            return None
        return self.get_job_status(workspace_id, str(row["job_id"]))

    # ---- Overview, Querying & Step 3 Human Review Controls -----------------

    def get_overview(self, workspace_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            msets = [dict(r) for r in conn.execute("SELECT slug, name, description FROM sms_module_sets ORDER BY sort_order ASC").fetchall()]
            rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT conversation_id, platform, title, module_set, project_module, value_tier,
                              classification_status, classification_error, char_count, turn_count
                       FROM sms_sessions WHERE workspace_id = ?""",
                    (workspace_id,),
                ).fetchall()
            ]
            dissection_count = int(
                conn.execute("SELECT COUNT(*) FROM sms_dissections WHERE workspace_id = ?", (workspace_id,)).fetchone()[0]
            )

        by_set: dict[str, dict[str, Any]] = {
            m["slug"]: {
                "slug": m["slug"],
                "name": m["name"],
                "description": m["description"],
                "session_count": 0,
                "char_count": 0,
                "project_modules": {},
            }
            for m in msets
        }
        status_counts = {"pending": 0, "classified": 0, "manual": 0, "error": 0}
        tier_counts: dict[str, int] = {}
        llm_errors: list[dict[str, str]] = []

        for r in rows:
            st = str(r.get("classification_status") or "pending")
            status_counts[st] = status_counts.get(st, 0) + 1
            if st == "error" and r.get("classification_error"):
                llm_errors.append({
                    "conversation_id": r["conversation_id"],
                    "title": r["title"],
                    "error": r["classification_error"],
                })
            vt = str(r.get("value_tier") or "")
            if vt:
                tier_counts[vt] = tier_counts.get(vt, 0) + 1
            ms = str(r.get("module_set") or "")
            if ms in by_set:
                by_set[ms]["session_count"] += 1
                by_set[ms]["char_count"] += int(r.get("char_count") or 0)
                pm = str(r.get("project_module") or "General")
                by_set[ms]["project_modules"][pm] = by_set[ms]["project_modules"].get(pm, 0) + 1

        module_sets_out = []
        for m in msets:
            entry = by_set[m["slug"]]
            pm_list = sorted(
                [{"name": k, "count": v} for k, v in entry["project_modules"].items()],
                key=lambda x: (-x["count"], x["name"].lower()),
            )
            module_sets_out.append({
                "slug": entry["slug"],
                "name": entry["name"],
                "description": entry["description"],
                "session_count": entry["session_count"],
                "char_count": entry["char_count"],
                "project_modules": pm_list,
            })

        return {
            "total_sessions": len(rows),
            "status_counts": status_counts,
            "value_tier_counts": tier_counts,
            "dissection_count": dissection_count,
            "module_sets": module_sets_out,
            "llm_errors": llm_errors[:40],
            "latest_job": self.get_latest_job_status(workspace_id),
        }

    def list_sessions(
        self,
        workspace_id: str,
        *,
        module_set: str = "",
        project_module: str = "",
        value_tier: str = "",
        status: str = "",
        q: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses = ["workspace_id = ?"]
        params: list[Any] = [workspace_id]
        if module_set.strip():
            clauses.append("module_set = ?")
            params.append(module_set.strip())
        if project_module.strip():
            clauses.append("LOWER(project_module) = LOWER(?)")
            params.append(project_module.strip())
        if value_tier.strip():
            clauses.append("value_tier = ?")
            params.append(value_tier.strip().upper())
        if status.strip():
            clauses.append("classification_status = ?")
            params.append(status.strip().lower())
        if q.strip():
            like = f"%{q.strip().lower()}%"
            clauses.append("(LOWER(title) LIKE ? OR LOWER(core_ideal) LIKE ? OR LOWER(project_module) LIKE ?)")
            params.extend([like, like, like])

        where = " AND ".join(clauses)
        lim = max(1, min(int(limit or 100), 500))
        off = max(0, int(offset or 0))
        with self._lock, self._connect() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM sms_sessions WHERE {where}", params).fetchone()[0])
            rows = [
                dict(r)
                for r in conn.execute(
                    f"""SELECT conversation_id, platform, title, turn_count, char_count, drift_quarantined_count,
                               module_set, project_module, core_ideal, value_tier, classification_status,
                               classification_error, classified_model, classified_at, updated_at
                        FROM sms_sessions WHERE {where}
                        ORDER BY updated_at DESC, title ASC LIMIT ? OFFSET ?""",
                    [*params, lim, off],
                ).fetchall()
            ]
        return {"total": total, "limit": lim, "offset": off, "sessions": rows}

    def reassign_session(
        self,
        workspace_id: str,
        conversation_id: str,
        *,
        module_set: str,
        project_module: str | None = None,
        value_tier: str | None = None,
        core_ideal: str | None = None,
    ) -> dict[str, Any]:
        mset = str(module_set or "").strip().lower()
        if mset not in CANONICAL_MODULE_SET_SLUGS:
            raise ValueError(f"Invalid module_set '{mset}'")
        vt_clean: str | None = None
        if value_tier is not None and value_tier.strip():
            vt_clean = value_tier.strip().upper()
            if vt_clean not in CANONICAL_VALUE_TIER_SET:
                raise ValueError(f"Invalid value_tier '{vt_clean}'")
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sms_sessions WHERE workspace_id = ? AND conversation_id = ?",
                (workspace_id, conversation_id),
            ).fetchone()
            if not row:
                raise KeyError("Session not found in Module System registry.")
            next_proj = project_module.strip() if (project_module is not None and project_module.strip()) else str(row["project_module"] or mset.replace("-", " ").title())
            next_tier = vt_clean or str(row["value_tier"] or "CORE_PROJECT")
            next_ideal = core_ideal.strip() if (core_ideal is not None and core_ideal.strip()) else str(row["core_ideal"] or "")
            conn.execute(
                """UPDATE sms_sessions
                   SET module_set = ?, project_module = ?, value_tier = ?, core_ideal = ?,
                       classification_status = 'manual', classification_error = '', updated_at = ?
                   WHERE workspace_id = ? AND conversation_id = ?""",
                (mset, next_proj, next_tier, next_ideal, now, workspace_id, conversation_id),
            )
            conn.execute(
                "UPDATE sms_dissections SET module_set = ?, project_module = ?, updated_at = ? WHERE workspace_id = ? AND conversation_id = ?",
                (mset, next_proj, now, workspace_id, conversation_id),
            )
            updated = dict(
                conn.execute(
                    "SELECT * FROM sms_sessions WHERE workspace_id = ? AND conversation_id = ?",
                    (workspace_id, conversation_id),
                ).fetchone()
            )
        return updated

    def merge_project_modules(
        self,
        workspace_id: str,
        source_project_module: str,
        target_project_module: str,
        *,
        target_module_set: str | None = None,
    ) -> dict[str, Any]:
        src = str(source_project_module or "").strip()
        dst = str(target_project_module or "").strip()
        if not src or not dst:
            raise ValueError("Both source_project_module and target_project_module are required.")
        if target_module_set and target_module_set.strip().lower() not in CANONICAL_MODULE_SET_SLUGS:
            raise ValueError(f"Invalid target_module_set '{target_module_set}'")
        now = _utc_now()
        with self._lock, self._connect() as conn:
            if target_module_set:
                tset = target_module_set.strip().lower()
                cur = conn.execute(
                    """UPDATE sms_sessions SET project_module = ?, module_set = ?, updated_at = ?
                       WHERE workspace_id = ? AND LOWER(project_module) = LOWER(?)""",
                    (dst, tset, now, workspace_id, src),
                )
                conn.execute(
                    """UPDATE sms_dissections SET project_module = ?, module_set = ?, updated_at = ?
                       WHERE workspace_id = ? AND LOWER(project_module) = LOWER(?)""",
                    (dst, tset, now, workspace_id, src),
                )
            else:
                cur = conn.execute(
                    """UPDATE sms_sessions SET project_module = ?, updated_at = ?
                       WHERE workspace_id = ? AND LOWER(project_module) = LOWER(?)""",
                    (dst, now, workspace_id, src),
                )
                conn.execute(
                    """UPDATE sms_dissections SET project_module = ?, updated_at = ?
                       WHERE workspace_id = ? AND LOWER(project_module) = LOWER(?)""",
                    (dst, now, workspace_id, src),
                )
        return {
            "merged_count": cur.rowcount,
            "source_project_module": src,
            "target_project_module": dst,
            "target_module_set": target_module_set or None,
        }

    # ---- Step 4: On-Demand Context Packets & Portfolio Ask -----------------

    def build_context_packet(
        self,
        workspace_id: str,
        *,
        module_set: str = "",
        project_module: str = "",
        topic: str = "",
        max_chars: int = 16000,
        include_4layer: bool = True,
    ) -> dict[str, Any]:
        budget = max(2000, min(int(max_chars or 16000), 64000))
        clauses = ["workspace_id = ?"]
        params: list[Any] = [workspace_id]
        if module_set.strip():
            clauses.append("module_set = ?")
            params.append(module_set.strip().lower())
        if project_module.strip():
            clauses.append("LOWER(project_module) = LOWER(?)")
            params.append(project_module.strip())
        if topic.strip():
            like = f"%{topic.strip().lower()}%"
            clauses.append("(LOWER(title) LIKE ? OR LOWER(core_ideal) LIKE ? OR LOWER(project_module) LIKE ? OR LOWER(card_text) LIKE ?)")
            params.extend([like, like, like, like])

        with self._lock, self._connect() as conn:
            total_archive_chars = int(
                conn.execute("SELECT COALESCE(SUM(char_count), 0) FROM sms_sessions WHERE workspace_id = ?", (workspace_id,)).fetchone()[0]
            )
            sessions = [
                dict(r)
                for r in conn.execute(
                    f"""SELECT conversation_id, platform, title, turn_count, char_count,
                               module_set, project_module, core_ideal, value_tier
                        FROM sms_sessions WHERE {' AND '.join(clauses)}
                        ORDER BY CASE value_tier
                            WHEN 'CORE_PROJECT' THEN 1
                            WHEN 'PRODUCT_IDEA' THEN 2
                            WHEN 'RESEARCH' THEN 3
                            WHEN 'ONE_OFF_UTILITY' THEN 4
                            ELSE 5 END, char_count DESC LIMIT 120""",
                    params,
                ).fetchall()
            ]
            dissections: list[dict[str, Any]] = []
            if include_4layer and sessions:
                cids = [s["conversation_id"] for s in sessions]
                placeholders = ",".join("?" for _ in cids)
                for row in conn.execute(
                    f"""SELECT * FROM sms_dissections
                        WHERE workspace_id = ? AND conversation_id IN ({placeholders})
                        ORDER BY created_at DESC LIMIT 40""",
                    [workspace_id, *cids],
                ).fetchall():
                    d = dict(row)
                    d["scia_4layer_profile"] = json.loads(d.pop("scia_4layer_profile_json") or "{}")
                    d["next_watering_needed"] = json.loads(d.pop("next_watering_needed_json") or "[]")
                    dissections.append(d)

        scope_label = " / ".join(x for x in (module_set, project_module, topic) if x) or "All Organized Modules"
        lines: list[str] = [
            f"# SCIA Context Packet — {scope_label}",
            f"- **Sessions in scope:** {len(sessions)}",
            f"- **Verified 4-layer dissections included:** {len(dissections)}",
            "",
            "## Organized Sessions & Core Ideals",
        ]
        source_refs: list[dict[str, Any]] = []
        used_chars = sum(len(x) + 1 for x in lines)

        for s in sessions:
            ref_tag = f"{s['conversation_id']}:t001"
            entry = (
                f"- **[{s['value_tier'] or 'UNCLASSIFIED'}]** `{s['module_set'] or 'unassigned'}` / **{s['project_module'] or 'General'}** — "
                f"**{s['title']}** ({s['platform']}, {s['turn_count']} turns, ref `{ref_tag}`): "
                f"{s['core_ideal'] or '(not yet classified)'}"
            )
            if used_chars + len(entry) + 2 > budget:
                break
            lines.append(entry)
            used_chars += len(entry) + 1
            source_refs.append({
                "source_ref": ref_tag,
                "conversation_id": s["conversation_id"],
                "title": s["title"],
                "platform": s["platform"],
                "module_set": s["module_set"],
                "project_module": s["project_module"],
            })

        if dissections and used_chars + 160 < budget:
            lines.append("")
            lines.append("## Verified SCIA 4-Layer Assets (MI / MKH / MIKH / MIE)")
            for d in dissections:
                header = f"### {d['title']} [{d['scia_maturity_stage']}] (ref `{d['conversation_id']}`)"
                if used_chars + len(header) + 10 > budget:
                    break
                lines.append(header)
                used_chars += len(header) + 1
                prof = d.get("scia_4layer_profile") or {}
                for lname in ("MI", "MKH", "MIKH", "MIE"):
                    entries = (prof.get(lname) or {}).get("entries") or []
                    for ent in entries[:3]:
                        ref = f"{d['conversation_id']}:{ent.get('turn_id') or 't001'}"
                        bline = f"  - **{lname}** (`{ref}`): {ent.get('statement','')} — *\"{ent.get('verbatim_quote','')[:140]}\"*"
                        if used_chars + len(bline) + 2 > budget:
                            break
                        lines.append(bline)
                        used_chars += len(bline) + 1

        packet_md = "\n".join(lines).strip() + "\n"
        matched_raw_chars = sum(int(s.get("char_count") or 0) for s in sessions)
        denom = max(total_archive_chars, matched_raw_chars, 1)
        reduction_pct = round(max(0.0, (1.0 - (len(packet_md) / denom)) * 100.0), 2)

        return {
            "scope": scope_label,
            "session_count": len(sessions),
            "dissection_count": len(dissections),
            "raw_archive_chars": total_archive_chars,
            "matched_raw_chars": matched_raw_chars,
            "packet_chars": len(packet_md),
            "estimated_tokens": max(1, len(packet_md) // 4),
            "context_reduction_pct": reduction_pct,
            "source_references": source_refs,
            "packet_md": packet_md,
        }

    def ask_portfolio(
        self,
        workspace_id: str,
        question: str,
        *,
        provider_slot: str | None = None,
        module_set: str = "",
        exclude_personal: bool = True,
        llm_caller: Callable[..., tuple[str, dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        q = str(question or "").strip()
        if not q:
            raise ValueError("Question is required.")
        cfg = self.resolve_slot_config(workspace_id, provider_slot)
        clauses = ["workspace_id = ?", "classification_status IN ('classified', 'manual')"]
        params: list[Any] = [workspace_id]
        if module_set.strip():
            clauses.append("module_set = ?")
            params.append(module_set.strip().lower())
        elif exclude_personal:
            clauses.append("module_set != 'personal-life-and-relationships'")

        with self._lock, self._connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    f"""SELECT conversation_id, platform, title, module_set, project_module, value_tier, core_ideal, turn_count
                        FROM sms_sessions WHERE {' AND '.join(clauses)}
                        ORDER BY CASE value_tier
                            WHEN 'CORE_PROJECT' THEN 1
                            WHEN 'PRODUCT_IDEA' THEN 2
                            WHEN 'RESEARCH' THEN 3
                            ELSE 4 END, turn_count DESC LIMIT 220""",
                    params,
                ).fetchall()
            ]
        if not rows:
            raise ValueError("No classified conversations are in the Module System yet. Run the Conversation-Card LLM Classifier first.")

        digest_lines = [
            f"- [{r['module_set']} / {r['project_module']} | {r['value_tier']} | {r['platform']}] {r['title']}: {r['core_ideal']}"
            for r in rows
        ]
        portfolio_context = "\n".join(digest_lines)[:26000]
        sys_prompt = (
            "You are the SeedReflections Portfolio Strategist. Answer the owner's question strictly using the "
            "organized Module Sets and Core Ideals registry below. Cite exact Project Modules, conversation titles, "
            "and platforms. Group recommendations clearly (what is highest leverage, what can start today, and "
            "cross-platform connections). Never invent projects that are not in the registry."
        )
        caller = llm_caller or call_llm_raw
        is_groq = "groq.com" in (cfg.get("api_url") or "").lower()
        call_kwargs: dict[str, Any] = {
            "provider_kind": cfg["provider_kind"],
            "api_url": cfg["api_url"],
            "model": cfg["model"],
            "api_key": cfg["api_key"],
            "system_prompt": sys_prompt,
            "user_prompt": f"OWNER QUESTION:\n{q}\n\nORGANIZED PORTFOLIO REGISTRY ({len(rows)} classified threads):\n{portfolio_context}",
            "temperature": 0.2,
            "max_tokens": 940 if is_groq else 3000,
        }
        if llm_caller is None and is_groq:
            call_kwargs["reasoning_effort"] = "none"
        answer, meta = caller(**call_kwargs)
        # Strip <think> blocks from prose answer for clean UI rendering
        clean_answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.DOTALL | re.IGNORECASE).strip()
        return {
            "question": q,
            "sessions_consulted": len(rows),
            "model": meta.get("model") or cfg["model"],
            "answer_md": clean_answer,
        }

    # ---- Step 5: On-Demand Deep 4-Layer Dissection (MI / MKH / MIKH / MIE) -

    def dissect_on_demand(
        self,
        runtime: Any,
        workspace_id: str,
        *,
        conversation_id: str = "",
        project_module: str = "",
        module_set: str = "",
        max_conversations: int = 5,
        max_chunks: int = 8,
        provider_slot: str | None = None,
        override_config: dict[str, str] | None = None,
        llm_caller: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> dict[str, Any]:
        """Run full-transcript SCIA 4-layer (MI / MKH / MIKH / MIE) dissection ONLY on demand
        for explicitly selected thread(s), Project Module, or Module Set."""
        from scia_api import archive_bridge

        cfg = override_config or self.resolve_slot_config(workspace_id, provider_slot)
        is_groq = "groq.com" in (cfg.get("api_url") or "").lower()
        targets: list[dict[str, str]] = []
        if conversation_id.strip():
            with self._lock, self._connect() as conn:
                r = conn.execute(
                    "SELECT conversation_id, module_set, project_module, title FROM sms_sessions WHERE workspace_id = ? AND conversation_id = ?",
                    (workspace_id, conversation_id.strip()),
                ).fetchone()
            targets.append({
                "conversation_id": conversation_id.strip(),
                "module_set": str(r["module_set"]) if r else "",
                "project_module": str(r["project_module"]) if r else "",
                "title": str(r["title"]) if r else "",
            })
        elif project_module.strip() or module_set.strip():
            clauses = ["workspace_id = ?"]
            params: list[Any] = [workspace_id]
            if module_set.strip():
                clauses.append("module_set = ?")
                params.append(module_set.strip().lower())
            if project_module.strip():
                clauses.append("LOWER(project_module) = LOWER(?)")
                params.append(project_module.strip())
            with self._lock, self._connect() as conn:
                rows = conn.execute(
                    f"SELECT conversation_id, module_set, project_module, title FROM sms_sessions WHERE {' AND '.join(clauses)} ORDER BY char_count DESC LIMIT ?",
                    [*params, max(1, min(int(max_conversations or 5), 15))],
                ).fetchall()
            targets = [dict(r) for r in rows]
        else:
            raise ValueError("Specify conversation_id, project_module, or module_set for on-demand dissection.")

        if not targets:
            raise ValueError("No matching conversations found to dissect.")

        saved_dissections: list[dict[str, Any]] = []
        llm_errors: list[dict[str, str]] = []
        caller = llm_caller or call_llm_json
        chunk_max_chars = 11500 if is_groq else 24000
        dissect_max_tokens = 920 if is_groq else 4096

        for tgt in targets:
            cid = tgt["conversation_id"]
            detail = archive_bridge.get_conversation(runtime, workspace_id, cid)
            if not detail:
                llm_errors.append({"conversation_id": cid, "error": "Conversation not found in workspace archive."})
                continue
            conv_meta = detail.get("conversation") if isinstance(detail.get("conversation"), dict) else detail
            title, _plat, turns = reconstruct_conversation_turns({
                "title": conv_meta.get("title") or tgt.get("title") or "Untitled",
                "platform": conv_meta.get("platform") or "generic",
                "messages": detail.get("messages") or [],
            })
            surviving, drift_log = quarantine_drift_turns(turns)
            chunks = chunk_turns(surviving, max_chars=chunk_max_chars)
            if not chunks:
                llm_errors.append({"conversation_id": cid, "error": "No surviving turns to dissect."})
                continue

            raw_chunk_seeds: list[dict[str, Any]] = []
            selected_chunks = chunks[: max(1, int(max_chunks or 8))]
            for ch_idx, ch in enumerate(selected_chunks):
                if is_groq and ch_idx > 0:
                    sleep_fn(45.0)
                prompt = build_scia_4layer_prompt(title, ch, drift_log, compact=is_groq)
                try:
                    call_kwargs: dict[str, Any] = {
                        "provider_kind": cfg["provider_kind"],
                        "api_url": cfg["api_url"],
                        "model": cfg["model"],
                        "api_key": cfg["api_key"],
                        "system_prompt": "You are the SCIA 4-Layer Dissector. Output ONLY strict JSON.",
                        "user_prompt": prompt,
                        "temperature": 0.1,
                        "max_tokens": dissect_max_tokens,
                    }
                    if llm_caller is None:
                        call_kwargs["reasoning_effort"] = "none" if is_groq else None
                        call_kwargs["sleep_fn"] = sleep_fn
                    raw_parsed, meta = caller(**call_kwargs)
                except Exception as exc:
                    llm_errors.append({"conversation_id": cid, "title": title, "chunk_index": str(ch_idx), "error": str(exc)})
                    break
                verified_seeds, stats = verify_and_normalize_4layer_seeds(raw_parsed, ch, drift_log)
                for s in verified_seeds:
                    s["grounding_stats"] = {**stats, "total_chunks_in_thread": len(chunks), "chunks_dissected": len(selected_chunks)}
                    s["model_used"] = meta.get("model") or cfg["model"]
                    raw_chunk_seeds.append(s)

            per_thread_seeds = merge_4layer_seeds(raw_chunk_seeds)

            now = _utc_now()
            with self._lock, self._connect() as conn:
                for seed in per_thread_seeds:
                    did = f"dis_{uuid.uuid4().hex[:12]}"
                    conn.execute(
                        """INSERT INTO sms_dissections(
                               dissection_id, workspace_id, conversation_id, module_set, project_module,
                               title, description, status, scia_maturity_stage, scia_4layer_profile_json,
                               next_watering_needed_json, drift_correction_log_json, grounding_stats_json,
                               model_used, created_at, updated_at
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            did,
                            workspace_id,
                            cid,
                            tgt.get("module_set") or "",
                            tgt.get("project_module") or "",
                            seed["title"],
                            seed["description"],
                            seed["status"],
                            seed["scia_maturity_stage"],
                            json.dumps(seed["scia_4layer_profile"], ensure_ascii=False),
                            json.dumps(seed["next_watering_needed"], ensure_ascii=False),
                            json.dumps(seed["drift_correction_log"], ensure_ascii=False),
                            json.dumps(seed.get("grounding_stats") or {}, ensure_ascii=False),
                            seed.get("model_used") or cfg["model"],
                            now,
                            now,
                        ),
                    )
                    saved_dissections.append({"dissection_id": did, "conversation_id": cid, **seed})

        return {
            "dissected_conversations": len(targets),
            "seeds_created": len(saved_dissections),
            "dissections": saved_dissections,
            "llm_errors": llm_errors,
        }

    def list_dissections(
        self,
        workspace_id: str,
        *,
        module_set: str = "",
        project_module: str = "",
        conversation_id: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["workspace_id = ?"]
        params: list[Any] = [workspace_id]
        if module_set.strip():
            clauses.append("module_set = ?")
            params.append(module_set.strip().lower())
        if project_module.strip():
            clauses.append("LOWER(project_module) = LOWER(?)")
            params.append(project_module.strip())
        if conversation_id.strip():
            clauses.append("conversation_id = ?")
            params.append(conversation_id.strip())
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM sms_dissections WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
                [*params, max(1, min(int(limit or 100), 300))],
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            d["scia_4layer_profile"] = json.loads(d.pop("scia_4layer_profile_json") or "{}")
            d["next_watering_needed"] = json.loads(d.pop("next_watering_needed_json") or "[]")
            d["drift_correction_log"] = json.loads(d.pop("drift_correction_log_json") or "[]")
            d["grounding_stats"] = json.loads(d.pop("grounding_stats_json") or "{}")
            out.append(d)
        return out

    def export_qwen_training_jsonl(self, runtime: Any, workspace_id: str) -> tuple[str, int]:
        """Export verified 4-layer dissections paired with original conversations as Qwen3 QLoRA JSONL."""
        from scia_api import archive_bridge

        items = self.list_dissections(workspace_id, limit=300)
        by_cid: dict[str, list[dict[str, Any]]] = {}
        for d in items:
            by_cid.setdefault(d["conversation_id"], []).append(d)

        lines: list[str] = []
        for cid, group in sorted(by_cid.items()):
            detail = archive_bridge.get_conversation(runtime, workspace_id, cid)
            if not detail:
                continue
            conv_meta = detail.get("conversation") if isinstance(detail.get("conversation"), dict) else detail
            title, _plat, turns = reconstruct_conversation_turns({
                "title": conv_meta.get("title") or cid,
                "platform": conv_meta.get("platform") or "generic",
                "messages": detail.get("messages") or [],
            })
            surviving, drift_log = quarantine_drift_turns(turns)
            if not surviving:
                continue
            user_prompt = build_scia_4layer_prompt(title, surviving[:40], drift_log)
            target_obj = {
                "seeds": [
                    {
                        "title": s["title"],
                        "description": s["description"],
                        "status": s["status"],
                        "scia_maturity_stage": s["scia_maturity_stage"],
                        "MI": (s["scia_4layer_profile"].get("MI") or {}).get("entries", []),
                        "MKH": (s["scia_4layer_profile"].get("MKH") or {}).get("entries", []),
                        "MIKH": (s["scia_4layer_profile"].get("MIKH") or {}).get("entries", []),
                        "MIE": (s["scia_4layer_profile"].get("MIE") or {}).get("entries", []),
                        "next_watering_needed": s["next_watering_needed"],
                    }
                    for s in group
                ]
            }
            rec = {
                "messages": [
                    {"role": "system", "content": "You are the SCIA In-Seed Reflection Dissector. Output strictly verified MI/MKH/MIKH/MIE JSON."},
                    {"role": "user", "content": user_prompt},
                    {"role": "assistant", "content": json.dumps(target_obj, ensure_ascii=False)},
                ]
            }
            lines.append(json.dumps(rec, ensure_ascii=False))
        return ("\n".join(lines) + ("\n" if lines else "")), len(lines)
