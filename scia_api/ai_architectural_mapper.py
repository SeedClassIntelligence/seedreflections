"""AI Architectural Mapping for SeedReflections.

Extracts genuine architectural concepts, engineering/product decisions, system
designs, and open architectural questions from archived conversations using
ModelGatewayV2 — clearly distinguished from rule-based phrase matching and
strictly grounded against real messages before entering the human Review inbox.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

import archive_store
import tenant_archive_store
import workspace_store
from model_invoke import ModelCallError
from scia_api.deps import AppRuntime
from scia_api.model_gateway_v2 import ModelRoute
from scia_api.model_router import (
    DEFAULT_OPENROUTER_LANES,
    openrouter_base_url,
    openrouter_zdr_enabled,
)

VALID_AI_KINDS = frozenset({"architecture", "idea", "decision", "question"})

_SYSTEM_PROMPT = """You are SeedReflections' Architectural Analyst.
Your job is to read a conversation transcript and extract ONLY genuine, high-signal architectural concepts, engineering/product decisions, system designs, or open architectural questions — NEVER surface keyword phrases, illustrative side examples, or filler.

Rules:
1. Extract between 0 and 6 of the MOST substantive architectural findings from the conversation. If the conversation is casual chat or has no real ideas/architecture/decisions, return {"findings": []}.
2. NEVER extract a passing example phrase (e.g. if a user tests a framework with an example about "rural identity" or "food pantry", the architectural finding is about the framework/pipeline/methodology — NOT "rural identity").
3. Every finding MUST point to an exact message ordinal (`message_ordinal`, 0-based integer from `[MSG N · ...]`) and include a short VERBATIM `quote` copied directly from that message so the user can verify it in context.
4. Use one of these exact `kind` values:
   - "architecture": a core system architecture, module boundary, data flow, or structural mechanism
   - "decision": an explicit engineering, design, or strategic decision and its rationale
   - "idea": a substantive product/feature/concept proposal worth carrying forward
   - "question": an unresolved architectural tension, tradeoff, or open design question
5. Return ONLY valid JSON matching this exact schema (no prose outside JSON):
{
  "findings": [
    {
      "kind": "architecture",
      "title": "Concise architectural concept title (<= 85 chars)",
      "interpretation": "Clear 1-3 sentence architectural explanation of the concept/decision and why it matters.",
      "message_ordinal": 0,
      "quote": "Short verbatim excerpt copied from that message (20-180 chars)",
      "rationale": "One sentence explaining why this is a substantive architectural finding rather than surface phrasing.",
      "confidence": 0.85
    }
  ]
}
"""


def _openrouter_fast_models() -> tuple[str, str]:
    lane = DEFAULT_OPENROUTER_LANES["fast"]
    primary = (os.environ.get(lane["env_model"]) or "").strip() or lane["default_model"]
    fallback = (os.environ.get(lane["env_fallback"]) or "").strip() or lane["default_fallback"]
    return primary, fallback


def _workspace_ai_settings(workspace_id: str) -> dict[str, Any]:
    try:
        ws = workspace_store.load_workspace(workspace_id=workspace_id)
    except Exception as exc:
        raise ValueError(
            f"Could not read saved AI settings ({exc}); refusing to choose a billing or privacy mode automatically."
        ) from None
    if not isinstance(ws, dict):
        return {}
    return dict(ws.get("settings") or {})


def resolve_mapper_route(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    provider: str | None = None,
    model: str | None = None,
    billed: str | None = None,
) -> ModelRoute:
    """Resolve an active, spend-governed ModelRoute honoring the user's saved AI mode & provider."""
    req_provider = (provider or "").strip().lower()
    req_model = (model or "").strip()
    req_billed = (billed or "").strip().lower()
    or_primary, or_fallback = _openrouter_fast_models()
    saved = _workspace_ai_settings(workspace_id)
    explicit_saved_mode = str(saved.get("api_mode") or "").strip().lower()
    saved_mode = explicit_saved_mode or ("managed" if runtime.mode != "local" else "")
    saved_provider = str(saved.get("llm_provider") or "").strip().lower()
    saved_model = str(saved.get("llm_model") or "").strip()
    is_own_key_enforced = req_billed == "own_key" or explicit_saved_mode == "self_hosted"

    catalog = runtime.gateway.catalog_status(workspace_id, mode=runtime.mode)
    platform_ai = catalog.get("platform_ai") or {}
    own_key = catalog.get("own_key") or {}

    def _find_ollama_provider() -> dict[str, Any] | None:
        for p in platform_ai.get("providers") or []:
            if p.get("provider") == "ollama" and p.get("available"):
                return p
        return None

    if req_provider:
        if req_provider == "ollama":
            ol = _find_ollama_provider()
            if not ol:
                raise ValueError(
                    "Local Ollama was requested, but Ollama is not available on this machine. Start Ollama, add a personal API key in Settings, or switch to Managed AI."
                )
            installed = list(ol.get("installed_models") or [])
            models = list(ol.get("models") or [])
            return ModelRoute(
                provider="ollama",
                model=req_model or saved_model or (installed[0] if installed else (models[0] if models else "qwen2.5:7b")),
                api_url=os.environ.get("OLLAMA_HOST", ""),
                api_key="",
                billed="local",
                max_tokens=2048,
                timeout=120.0,
            )

        if is_own_key_enforced:
            use_billed = "own_key"
        elif req_billed:
            use_billed = req_billed
        elif runtime.gateway.resolve_workspace_key(workspace_id, req_provider):
            use_billed = "own_key"
        else:
            use_billed = "platform"

        api_key = (
            runtime.gateway.resolve_workspace_key(workspace_id, req_provider)
            if use_billed == "own_key"
            else runtime.gateway.resolve_platform_key(req_provider)
        )
        if not api_key:
            if use_billed == "own_key":
                raise ValueError(
                    f"Own-key mode is active, so SeedReflections will not fall back to platform-paid AI for '{req_provider}'. Add your personal API key in Settings or switch to Managed AI."
                )
            raise ValueError(f"No API key is configured for provider '{req_provider}'.")
        api_url = openrouter_base_url() if req_provider == "openrouter" else ""
        default_mod = or_primary if req_provider == "openrouter" else (req_model or saved_model or "")
        fallbacks = (or_fallback,) if req_provider == "openrouter" and not req_model else ()
        return ModelRoute(
            provider=req_provider,
            model=req_model or default_mod,
            api_url=api_url,
            api_key=api_key,
            billed="own_key" if use_billed == "own_key" else "platform",
            max_tokens=2048,
            timeout=90.0,
            fallback_models=fallbacks,
            zdr=openrouter_zdr_enabled(),
        )

    # Strict own-key / self-hosted mode: NEVER fall back to platform-paid AI.
    if is_own_key_enforced:
        if saved_provider == "ollama":
            ol = _find_ollama_provider()
            if ol:
                installed = list(ol.get("installed_models") or [])
                models = list(ol.get("models") or [])
                return ModelRoute(
                    provider="ollama",
                    model=req_model or saved_model or (installed[0] if installed else (models[0] if models else "qwen2.5:7b")),
                    api_url=os.environ.get("OLLAMA_HOST", ""),
                    api_key="",
                    billed="local",
                    max_tokens=2048,
                    timeout=120.0,
                )
            raise ValueError(
                "Self-hosted mode is configured for local Ollama, which is currently unavailable. Start Ollama, configure a personal API key in Settings, or switch to Managed AI."
            )

        if saved_provider and saved_provider != "managed":
            key = runtime.gateway.resolve_workspace_key(workspace_id, saved_provider)
            if key:
                chosen_model = req_model or saved_model or (
                    or_primary if saved_provider == "openrouter" else next(
                        (m for p in (own_key.get("providers") or []) if p.get("provider") == saved_provider for m in (p.get("models") or [])),
                        "",
                    )
                )
                return ModelRoute(
                    provider=saved_provider,
                    model=chosen_model,
                    api_url=openrouter_base_url() if saved_provider == "openrouter" else "",
                    api_key=key,
                    billed="own_key",
                    max_tokens=2048,
                    timeout=90.0,
                    fallback_models=(or_fallback,) if saved_provider == "openrouter" and not chosen_model else (),
                    zdr=openrouter_zdr_enabled(),
                )
            raise ValueError(
                f"Own-key mode is active for '{saved_provider}', but no personal API key is saved. Add your personal API key in Settings or switch to Managed AI."
            )

        for p in own_key.get("providers") or []:
            if p.get("connected"):
                pid = str(p.get("provider") or "").lower()
                models = list(p.get("models") or [])
                chosen_model = req_model or (or_primary if pid == "openrouter" else (models[0] if models else ""))
                return ModelRoute(
                    provider=pid,
                    model=chosen_model,
                    api_url=openrouter_base_url() if pid == "openrouter" else "",
                    api_key=runtime.gateway.resolve_workspace_key(workspace_id, pid),
                    billed="own_key",
                    max_tokens=2048,
                    timeout=90.0,
                    fallback_models=(or_fallback,) if pid == "openrouter" and not req_model else (),
                    zdr=openrouter_zdr_enabled(),
                )
        raise ValueError(
            "Own-key mode is active, but no personal API key is connected. Add a personal API key in Settings or switch to Managed AI."
        )

    # Managed mode (or unset): prefer managed OpenRouter ZDR (fast/high-signal lane) when configured
    for p in platform_ai.get("providers") or []:
        if p.get("provider") == "openrouter" and p.get("available"):
            return ModelRoute(
                provider="openrouter",
                model=req_model or or_primary,
                api_url=openrouter_base_url(),
                api_key=runtime.gateway.resolve_platform_key("openrouter"),
                billed="platform",
                max_tokens=2048,
                timeout=90.0,
                fallback_models=(or_fallback,) if not req_model else (),
                zdr=openrouter_zdr_enabled(),
            )

    # Next prefer any other configured platform cloud provider
    for p in platform_ai.get("providers") or []:
        pid = str(p.get("provider") or "").lower()
        if pid and pid != "ollama" and p.get("available"):
            models = list(p.get("models") or [])
            return ModelRoute(
                provider=pid,
                model=req_model or (models[0] if models else ""),
                api_url="",
                api_key=runtime.gateway.resolve_platform_key(pid),
                billed="platform",
                max_tokens=2048,
                timeout=90.0,
                zdr=openrouter_zdr_enabled(),
            )

    # Next prefer user's own connected BYOK provider
    for p in own_key.get("providers") or []:
        if p.get("connected"):
            pid = str(p.get("provider") or "").lower()
            models = list(p.get("models") or [])
            chosen_model = req_model or (or_primary if pid == "openrouter" else (models[0] if models else ""))
            return ModelRoute(
                provider=pid,
                model=chosen_model,
                api_url=openrouter_base_url() if pid == "openrouter" else "",
                api_key=runtime.gateway.resolve_workspace_key(workspace_id, pid),
                billed="own_key",
                max_tokens=2048,
                timeout=90.0,
                fallback_models=(or_fallback,) if pid == "openrouter" and not req_model else (),
                zdr=openrouter_zdr_enabled(),
            )

    # Finally local Ollama if available
    for p in platform_ai.get("providers") or []:
        if p.get("provider") == "ollama" and p.get("available"):
            installed = list(p.get("installed_models") or [])
            models = list(p.get("models") or [])
            return ModelRoute(
                provider="ollama",
                model=req_model or (installed[0] if installed else (models[0] if models else "qwen2.5:7b")),
                api_url=os.environ.get("OLLAMA_HOST", ""),
                api_key="",
                billed="platform",
                max_tokens=2048,
                timeout=120.0,
            )

    raise ValueError(
        "No AI model is configured yet. Enable SeedReflections AI, add your own OpenRouter/provider key, or connect local Ollama to run AI Architectural Mapping."
    )


def build_architectural_transcript(
    title: str,
    platform: str,
    messages: list[dict[str, Any]],
    *,
    max_chars: int = 18000,
) -> tuple[str, dict[str, Any]]:
    """Build a bounded, ordinal-indexed transcript and report honest sampled vs complete coverage."""
    header = f"CONVERSATION TITLE: {title or 'Untitled'}\nSOURCE PLATFORM: {platform or 'archive'}\nTOTAL MESSAGES: {len(messages)}\n\n"
    total_messages = len(messages)
    if not messages:
        return header, {"messages_total": 0, "messages_included": 0, "sampled": False, "chars_included": len(header)}

    rendered: list[tuple[int, str, bool]] = []
    for msg in messages:
        ordinal = int(msg.get("ordinal") if msg.get("ordinal") is not None else len(rendered))
        role = str(msg.get("role") or "user").upper()
        body = str(msg.get("content") or "").strip()
        if not body:
            continue
        trimmed = False
        if len(body) > 2200:
            body = body[:1500].rstrip() + "\n[...middle trimmed...]\n" + body[-550:].lstrip()
            trimmed = True
        rendered.append((ordinal, f"[MSG {ordinal} · {role}]\n{body}\n", trimmed))

    total_len = sum(len(chunk) for _, chunk, _ in rendered)
    if total_len <= max_chars:
        text = header + "\n".join(chunk for _, chunk, _ in rendered)
        any_trimmed = any(tr for _, _, tr in rendered) or (len(rendered) < total_messages)
        return text, {
            "messages_total": total_messages,
            "messages_included": len(rendered),
            "sampled": bool(any_trimmed),
            "chars_included": len(text),
        }

    # Sample head, evenly-spaced middle, and tail while preserving ascending ordinal order
    selected_indices: list[int] = []
    n = len(rendered)
    head_end = min(n, 4)
    tail_start = max(head_end, n - 4)
    selected_indices.extend(range(0, head_end))
    middle_count = max(0, tail_start - head_end)
    if middle_count > 0:
        step = max(1, middle_count // 6)
        for idx in range(head_end, tail_start, step):
            selected_indices.append(idx)
    selected_indices.extend(range(tail_start, n))
    selected_indices = sorted(set(selected_indices))

    parts: list[str] = [header]
    used = len(header)
    included_msgs = 0
    for idx in selected_indices:
        chunk = rendered[idx][1]
        if used + len(chunk) > max_chars:
            remaining = max_chars - used
            if remaining > 260:
                parts.append(chunk[: remaining - 24].rstrip() + "\n[...]\n")
                included_msgs += 1
            break
        parts.append(chunk)
        used += len(chunk)
        included_msgs += 1
    text = "\n".join(parts)
    return text, {
        "messages_total": total_messages,
        "messages_included": included_msgs,
        "sampled": True,
        "chars_included": len(text),
    }


def build_architectural_transcript_windows(
    title: str,
    platform: str,
    messages: list[dict[str, Any]],
    *,
    window_chars: int = 18000,
    max_windows: int = 4,
) -> tuple[list[tuple[str, dict[str, Any]]], dict[str, Any]]:
    """Split long conversations into sequential non-overlapping windows so full threads can be analyzed."""
    header_base = f"CONVERSATION TITLE: {title or 'Untitled'}\nSOURCE PLATFORM: {platform or 'archive'}\nTOTAL MESSAGES: {len(messages)}\n"
    total_messages = len(messages)
    if not messages:
        empty_cov = {
            "messages_total": 0,
            "messages_included": 0,
            "windows_analyzed": 0,
            "windows_needed": 0,
            "sampled": False,
            "full_thread_covered": True,
            "coverage_pct": 100.0,
            "chars_included": 0,
        }
        return [], empty_cov

    rendered: list[tuple[int, str, bool]] = []
    for msg in messages:
        ordinal = int(msg.get("ordinal") if msg.get("ordinal") is not None else len(rendered))
        role = str(msg.get("role") or "user").upper()
        body = str(msg.get("content") or "").strip()
        if not body:
            continue
        trimmed = False
        if len(body) > 3200:
            body = body[:2200].rstrip() + "\n[...middle trimmed...]\n" + body[-800:].lstrip()
            trimmed = True
        rendered.append((ordinal, f"[MSG {ordinal} · {role}]\n{body}\n", trimmed))

    if not rendered:
        empty_cov = {
            "messages_total": total_messages,
            "messages_included": 0,
            "windows_analyzed": 0,
            "windows_needed": 0,
            "sampled": False,
            "full_thread_covered": True,
            "coverage_pct": 100.0,
            "chars_included": 0,
        }
        return [], empty_cov

    # Pack rendered messages into sequential windows up to window_chars each
    all_windows: list[list[tuple[int, str, bool]]] = []
    current: list[tuple[int, str, bool]] = []
    cur_chars = len(header_base) + 48
    for item in rendered:
        chunk_len = len(item[1]) + 1
        if current and (cur_chars + chunk_len > window_chars):
            all_windows.append(current)
            current = [item]
            cur_chars = len(header_base) + 48 + chunk_len
        else:
            current.append(item)
            cur_chars += chunk_len
    if current:
        all_windows.append(current)

    windows_needed = len(all_windows)
    capped_limit = max(1, int(max_windows or 1))
    if windows_needed <= capped_limit:
        selected_windows = all_windows
    else:
        # Evenly cover start, middle, and end windows when thread exceeds max_windows
        indices = sorted({
            0,
            windows_needed - 1,
            *[
                min(windows_needed - 1, int(round(i * (windows_needed - 1) / float(max(1, capped_limit - 1)))))
                for i in range(capped_limit)
            ],
        })[:capped_limit]
        selected_windows = [all_windows[i] for i in indices]

    out_windows: list[tuple[str, dict[str, Any]]] = []
    total_msgs_included = 0
    total_chars_included = 0
    any_trimmed = False
    for w_idx, w_items in enumerate(selected_windows, 1):
        ord_start = w_items[0][0]
        ord_end = w_items[-1][0]
        w_header = f"{header_base}WINDOW: {w_idx} of {len(selected_windows)} (messages {ord_start}–{ord_end})\n\n"
        w_text = w_header + "\n".join(x[1] for x in w_items)
        w_trimmed = any(x[2] for x in w_items)
        any_trimmed = any_trimmed or w_trimmed
        total_msgs_included += len(w_items)
        total_chars_included += len(w_text)
        out_windows.append(
            (
                w_text,
                {
                    "window_index": w_idx,
                    "windows_total": len(selected_windows),
                    "messages_total": total_messages,
                    "messages_included": len(w_items),
                    "sampled": bool(windows_needed > capped_limit or w_trimmed),
                    "chars_included": len(w_text),
                },
            )
        )

    full_covered = (windows_needed <= capped_limit) and not any_trimmed and (total_msgs_included >= len(rendered))
    coverage_pct = round(min(100.0, (total_msgs_included / float(max(1, len(rendered)))) * 100.0), 1)
    overall_cov = {
        "messages_total": total_messages,
        "messages_included": total_msgs_included,
        "windows_analyzed": len(out_windows),
        "windows_needed": windows_needed,
        "sampled": not full_covered,
        "full_thread_covered": full_covered,
        "coverage_pct": coverage_pct,
        "chars_included": total_chars_included,
    }
    return out_windows, overall_cov


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = str(raw_text or "").strip()
    if not text:
        return {"findings": []}
    # Strip fenced markdown blocks if the model wrapped JSON in ```json ... ```
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {"findings": []}


def _verify_and_ground_findings(
    raw_findings: Any,
    messages: list[dict[str, Any]],
    model_label: str,
    *,
    coverage: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Strictly verify every AI finding against an exact verbatim source quote (zero fabricated evidence)."""
    if not isinstance(raw_findings, list) or not messages:
        return [], 0
    by_ordinal: dict[int, dict[str, Any]] = {}
    for idx, msg in enumerate(messages):
        ord_val = int(msg.get("ordinal") if msg.get("ordinal") is not None else idx)
        by_ordinal[ord_val] = msg

    verified: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    rejected_unverified = 0
    coverage_suffix = ""
    if coverage and coverage.get("sampled"):
        coverage_suffix = f" [sampled {coverage.get('messages_included', 0)} of {coverage.get('messages_total', 0)} messages]"

    for raw in raw_findings[:8]:
        if not isinstance(raw, dict):
            continue
        title = re.sub(r"\s+", " ", str(raw.get("title") or "").strip())
        interpretation = re.sub(r"\s+", " ", str(raw.get("interpretation") or "").strip())
        if len(title) < 4 or len(interpretation) < 12:
            continue
        norm_title = title.lower()
        if norm_title in seen_titles:
            continue

        kind = str(raw.get("kind") or "idea").strip().lower()
        if kind not in VALID_AI_KINDS:
            kind = "idea"

        quote = str(raw.get("quote") or "").strip()
        if len(quote) < 10:
            rejected_unverified += 1
            continue

        try:
            req_ord = int(raw.get("message_ordinal"))
        except (TypeError, ValueError):
            req_ord = -1

        claimed_msg = by_ordinal.get(req_ord)
        matched_msg: dict[str, Any] | None = None
        verified_quote = ""

        # Strict substring verification: prefer claimed message_ordinal, else search real messages for exact verbatim quote.
        # NEVER attach a finding to a message if the quote itself does not occur verbatim in that message.
        q_low = quote.lower()
        if claimed_msg and q_low in str(claimed_msg.get("content") or "").lower():
            content_str = str(claimed_msg.get("content") or "")
            pos = content_str.lower().find(q_low)
            matched_msg = claimed_msg
            verified_quote = content_str[pos : pos + len(quote)]
        else:
            for msg in messages:
                content_str = str(msg.get("content") or "")
                pos = content_str.lower().find(q_low)
                if pos >= 0:
                    matched_msg = msg
                    verified_quote = content_str[pos : pos + len(quote)]
                    break

        if matched_msg is None or not verified_quote:
            rejected_unverified += 1
            continue

        try:
            conf = float(raw.get("confidence", 0.84))
        except (TypeError, ValueError):
            conf = 0.84
        conf = round(max(0.45, min(0.98, conf)), 2)

        raw_rationale = re.sub(r"\s+", " ", str(raw.get("rationale") or "").strip())
        base_rat = (
            f"AI architectural analysis ({model_label}): {raw_rationale}"
            if raw_rationale
            else f"AI architectural analysis ({model_label}): Extracted core architectural concept grounded in source message."
        )
        rationale = f"{base_rat}{coverage_suffix}"

        seen_titles.add(norm_title)
        verified.append(
            {
                "kind": kind,
                "title": title[:160],
                "interpretation": interpretation[:1800],
                "message_id": str(matched_msg["id"]),
                "message_ordinal": int(matched_msg.get("ordinal") or 0),
                "quote": verified_quote,
                "rationale": rationale[:600],
                "confidence": conf,
            }
        )

    return verified, rejected_unverified


def preview_mapper_plan(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    conversation_id: str | None = None,
    limit: int = 5,
    provider: str | None = None,
    model: str | None = None,
    billed: str | None = None,
) -> dict[str, Any]:
    """Return pre-run disclosure showing exact model, billing account, targets, and sampling before batch AI spend."""
    route = resolve_mapper_route(
        runtime,
        workspace_id,
        provider=provider,
        model=model,
        billed=billed,
    )
    bounded_limit = max(1, min(int(limit or 5), 20))
    is_local = workspace_id == "local"
    if conversation_id:
        target_ids = [str(conversation_id).strip()]
    else:
        target_ids = (
            archive_store.list_conversations_needing_ai_map(limit=bounded_limit)
            if is_local
            else tenant_archive_store.list_conversations_needing_ai_map(workspace_id, limit=bounded_limit)
        )
    targets: list[dict[str, Any]] = []
    will_sample = 0
    for cid in target_ids:
        detail = archive_store.get_conversation(cid) if is_local else tenant_archive_store.get_conversation(workspace_id, cid)
        if not detail:
            continue
        conv = detail.get("conversation") or {}
        msgs = list(detail.get("messages") or [])
        _, cov = build_architectural_transcript(str(conv.get("title") or ""), str(conv.get("platform") or ""), msgs)
        if cov.get("sampled"):
            will_sample += 1
        targets.append(
            {
                "conversation_id": cid,
                "title": str(conv.get("title") or "Untitled"),
                "platform": str(conv.get("platform") or "archive"),
                "message_count": len(msgs),
                "sampled": bool(cov.get("sampled")),
            }
        )
    account_label = (
        "Local Ollama (on this machine)"
        if route.provider == "ollama"
        else ("Your own API key" if route.billed == "own_key" else "SeedReflections Managed AI")
    )
    return {
        "ok": True,
        "provider": route.provider,
        "model": route.model,
        "billed": route.billed,
        "account_label": account_label,
        "target_count": len(targets),
        "will_sample_count": will_sample,
        "targets": targets,
        "note": (
            f"Long conversations over 18,000 characters use start/middle/end message sampling ({will_sample} in this batch). "
            "Every proposed finding requires an exact verified source quote and enters Review as pending."
        ),
    }


def extract_architectural_findings(
    runtime: AppRuntime,
    conversation_detail: dict[str, Any],
    route: ModelRoute,
    *,
    max_windows: int = 4,
) -> dict[str, Any]:
    """Run spend-governed multi-window AI architectural analysis on a single conversation."""
    conv = conversation_detail.get("conversation") or {}
    messages = list(conversation_detail.get("messages") or [])
    if not messages:
        return {
            "findings": [],
            "model": route.model,
            "cost_usd": 0.0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "rejected_unverified": 0,
            "coverage": {
                "messages_total": 0,
                "messages_included": 0,
                "windows_analyzed": 0,
                "windows_needed": 0,
                "sampled": False,
                "full_thread_covered": True,
                "coverage_pct": 100.0,
                "chars_included": 0,
            },
        }

    windows, coverage = build_architectural_transcript_windows(
        str(conv.get("title") or "Untitled"),
        str(conv.get("platform") or "archive"),
        messages,
        max_windows=max_windows,
    )

    served_model = route.model
    cost_usd = 0.0
    prompt_tokens = 0
    completion_tokens = 0
    all_verified: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    rejected_unverified = 0

    for w_text, _w_cov in windows:
        llm_messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Analyze this archived conversation window and extract ONLY genuine architectural ideas, "
                    "system decisions, design concepts, or open architectural questions as strict JSON.\n\n"
                    + w_text
                ),
            },
        ]
        chunks: list[str] = []
        for event in runtime.gateway.stream_chat(route, llm_messages, tools=None, caller="ai_architectural_map"):
            if event.kind == "delta" and event.text:
                chunks.append(event.text)
            elif event.kind == "done":
                served_model = event.model or served_model
                cost_usd = round(cost_usd + float(event.cost_usd or 0.0), 6)
                prompt_tokens += int(event.prompt_tokens or 0)
                completion_tokens += int(event.completion_tokens or 0)

        parsed = _extract_json_object("".join(chunks))
        w_verified, w_rejected = _verify_and_ground_findings(
            parsed.get("findings"), messages, served_model, coverage=coverage
        )
        rejected_unverified += w_rejected
        for item in w_verified:
            tkey = str(item.get("title") or "").strip().lower()
            if tkey and tkey not in seen_titles:
                seen_titles.add(tkey)
                all_verified.append(item)

    verified = all_verified[:16]
    return {
        "findings": verified,
        "model": served_model,
        "cost_usd": cost_usd,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "rejected_unverified": rejected_unverified,
        "coverage": coverage,
    }


def run_ai_architectural_map(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    conversation_id: str | None = None,
    limit: int = 5,
    provider: str | None = None,
    model: str | None = None,
    billed: str | None = None,
) -> dict[str, Any]:
    """Run bounded AI Architectural Mapping on one conversation or up to `limit` unmapped conversations."""
    route = resolve_mapper_route(
        runtime,
        workspace_id,
        provider=provider,
        model=model,
        billed=billed,
    )
    bounded_limit = max(1, min(int(limit or 5), 20))
    is_local = workspace_id == "local"

    if conversation_id:
        target_ids = [str(conversation_id).strip()]
    else:
        target_ids = (
            archive_store.list_conversations_needing_ai_map(limit=bounded_limit)
            if is_local
            else tenant_archive_store.list_conversations_needing_ai_map(workspace_id, limit=bounded_limit)
        )

    if not target_ids:
        return {
            "ok": True,
            "provider": route.provider,
            "model": route.model,
            "billed": route.billed,
            "conversations_analyzed": 0,
            "candidates_created": 0,
            "rejected_unverified": 0,
            "sampled_conversations": 0,
            "links_created": 0,
            "cost_usd": 0.0,
            "results": [],
            "message": "All substantive conversations already have AI architectural findings.",
        }

    total_created = 0
    total_rejected = 0
    sampled_conversations = 0
    total_cost = 0.0
    served_model = route.model
    results: list[dict[str, Any]] = []

    for cid in target_ids:
        detail = (
            archive_store.get_conversation(cid)
            if is_local
            else tenant_archive_store.get_conversation(workspace_id, cid)
        )
        if not detail:
            if conversation_id:
                raise KeyError("Conversation not found")
            continue

        extracted = extract_architectural_findings(runtime, detail, route)
        served_model = extracted["model"] or served_model
        total_cost += float(extracted.get("cost_usd") or 0.0)
        rej = int(extracted.get("rejected_unverified") or 0)
        total_rejected += rej
        cov = extracted.get("coverage") or {}
        if cov.get("sampled"):
            sampled_conversations += 1
        findings = extracted["findings"]
        stored = (
            archive_store.insert_ai_candidates(cid, findings, served_model)
            if is_local
            else tenant_archive_store.insert_ai_candidates(workspace_id, cid, findings, served_model)
        )
        created = int(stored.get("created") or 0)
        total_created += created
        results.append(
            {
                "conversation_id": cid,
                "title": str((detail.get("conversation") or {}).get("title") or ""),
                "candidates_created": created,
                "rejected_unverified": rej,
                "coverage": cov,
                "skipped_duplicates": int(stored.get("skipped_duplicates") or 0),
                "method": stored.get("method"),
            }
        )

    links_created = 0
    try:
        if is_local:
            links_created = int((archive_store.generate_candidate_links() or {}).get("created") or 0)
        else:
            links_created = int((tenant_archive_store.generate_links(workspace_id) or {}).get("links_created") or 0)
    except Exception:
        links_created = 0

    try:
        runtime.event_bus.publish(
            workspace_id,
            "archive.analyzed",
            {
                "method": f"ai_architectural:{served_model}",
                "conversations_analyzed": len(results),
                "candidates_created": total_created,
                "rejected_unverified": total_rejected,
                "links_created": links_created,
            },
        )
    except Exception:
        pass

    return {
        "ok": True,
        "provider": route.provider,
        "model": served_model,
        "billed": route.billed,
        "conversations_analyzed": len(results),
        "candidates_created": total_created,
        "rejected_unverified": total_rejected,
        "sampled_conversations": sampled_conversations,
        "links_created": links_created,
        "cost_usd": round(total_cost, 6),
        "results": results,
    }
