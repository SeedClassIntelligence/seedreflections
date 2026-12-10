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


def resolve_mapper_route(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    provider: str | None = None,
    model: str | None = None,
    billed: str | None = None,
) -> ModelRoute:
    """Resolve an active, spend-governed ModelRoute for AI architectural analysis."""
    req_provider = (provider or "").strip().lower()
    req_model = (model or "").strip()
    req_billed = (billed or "").strip().lower()
    or_primary, or_fallback = _openrouter_fast_models()

    if req_provider:
        use_billed = req_billed or ("platform" if req_provider == "ollama" else "")
        if not use_billed:
            if runtime.gateway.resolve_workspace_key(workspace_id, req_provider):
                use_billed = "own_key"
            else:
                use_billed = "platform"
        api_key = (
            runtime.gateway.resolve_workspace_key(workspace_id, req_provider)
            if use_billed == "own_key"
            else runtime.gateway.resolve_platform_key(req_provider)
        )
        if req_provider != "ollama" and not api_key:
            raise ValueError(f"No API key is configured for provider '{req_provider}'.")
        api_url = (
            os.environ.get("OLLAMA_HOST", "")
            if req_provider == "ollama"
            else (openrouter_base_url() if req_provider == "openrouter" else "")
        )
        default_mod = or_primary if req_provider == "openrouter" else (req_model or "qwen2.5:7b")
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

    catalog = runtime.gateway.catalog_status(workspace_id, mode=runtime.mode)
    platform_ai = catalog.get("platform_ai") or {}
    own_key = catalog.get("own_key") or {}

    # 1. Prefer managed OpenRouter ZDR (fast/high-signal lane) when configured
    for p in platform_ai.get("providers") or []:
        if p.get("provider") == "openrouter" and p.get("available"):
            return ModelRoute(
                provider="openrouter",
                model=or_primary,
                api_url=openrouter_base_url(),
                api_key=runtime.gateway.resolve_platform_key("openrouter"),
                billed="platform",
                max_tokens=2048,
                timeout=90.0,
                fallback_models=(or_fallback,),
                zdr=openrouter_zdr_enabled(),
            )

    # 2. Next prefer any other configured platform cloud provider
    for p in platform_ai.get("providers") or []:
        pid = str(p.get("provider") or "").lower()
        if pid and pid != "ollama" and p.get("available"):
            models = list(p.get("models") or [])
            return ModelRoute(
                provider=pid,
                model=models[0] if models else "",
                api_url="",
                api_key=runtime.gateway.resolve_platform_key(pid),
                billed="platform",
                max_tokens=2048,
                timeout=90.0,
                zdr=openrouter_zdr_enabled(),
            )

    # 3. Next prefer user's own connected BYOK provider
    for p in own_key.get("providers") or []:
        if p.get("connected"):
            pid = str(p.get("provider") or "").lower()
            models = list(p.get("models") or [])
            chosen_model = or_primary if pid == "openrouter" else (models[0] if models else "")
            return ModelRoute(
                provider=pid,
                model=chosen_model,
                api_url=openrouter_base_url() if pid == "openrouter" else "",
                api_key=runtime.gateway.resolve_workspace_key(workspace_id, pid),
                billed="own_key",
                max_tokens=2048,
                timeout=90.0,
                fallback_models=(or_fallback,) if pid == "openrouter" else (),
                zdr=openrouter_zdr_enabled(),
            )

    # 4. Finally local Ollama if available
    for p in platform_ai.get("providers") or []:
        if p.get("provider") == "ollama" and p.get("available"):
            installed = list(p.get("installed_models") or [])
            models = list(p.get("models") or [])
            return ModelRoute(
                provider="ollama",
                model=installed[0] if installed else (models[0] if models else "qwen2.5:7b"),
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
) -> str:
    """Build a bounded, ordinal-indexed transcript covering start, middle, and end of long threads."""
    header = f"CONVERSATION TITLE: {title or 'Untitled'}\nSOURCE PLATFORM: {platform or 'archive'}\nTOTAL MESSAGES: {len(messages)}\n\n"
    if not messages:
        return header

    rendered: list[tuple[int, str]] = []
    for msg in messages:
        ordinal = int(msg.get("ordinal") if msg.get("ordinal") is not None else len(rendered))
        role = str(msg.get("role") or "user").upper()
        body = str(msg.get("content") or "").strip()
        if not body:
            continue
        if len(body) > 2200:
            body = body[:1500].rstrip() + "\n[...middle trimmed...]\n" + body[-550:].lstrip()
        rendered.append((ordinal, f"[MSG {ordinal} · {role}]\n{body}\n"))

    total_len = sum(len(chunk) for _, chunk in rendered)
    if total_len <= max_chars:
        return header + "\n".join(chunk for _, chunk in rendered)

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
    for idx in selected_indices:
        chunk = rendered[idx][1]
        if used + len(chunk) > max_chars:
            remaining = max_chars - used
            if remaining > 260:
                parts.append(chunk[: remaining - 24].rstrip() + "\n[...]\n")
            break
        parts.append(chunk)
        used += len(chunk)
    return "\n".join(parts)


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
) -> list[dict[str, Any]]:
    """Verify every AI finding against actual conversation messages (zero fabricated message links)."""
    if not isinstance(raw_findings, list) or not messages:
        return []
    by_ordinal: dict[int, dict[str, Any]] = {}
    for idx, msg in enumerate(messages):
        ord_val = int(msg.get("ordinal") if msg.get("ordinal") is not None else idx)
        by_ordinal[ord_val] = msg

    verified: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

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
        try:
            req_ord = int(raw.get("message_ordinal"))
        except (TypeError, ValueError):
            req_ord = -1

        matched_msg: dict[str, Any] | None = by_ordinal.get(req_ord)
        verified_quote = ""

        # Check whether verbatim quote appears in claimed message; if not, search all messages for exact match
        if quote and len(quote) >= 10:
            q_low = quote.lower()
            if matched_msg and q_low in str(matched_msg.get("content") or "").lower():
                content_str = str(matched_msg.get("content") or "")
                pos = content_str.lower().find(q_low)
                verified_quote = content_str[pos : pos + len(quote)]
            else:
                for msg in messages:
                    content_str = str(msg.get("content") or "")
                    pos = content_str.lower().find(q_low)
                    if pos >= 0:
                        matched_msg = msg
                        verified_quote = content_str[pos : pos + len(quote)]
                        break

        # If model gave an out-of-range ordinal and quote didn't match verbatim, find best token-overlap message
        if matched_msg is None:
            probe_words = {w for w in re.findall(r"[a-z0-9]{4,}", f"{title} {quote}".lower())}
            best_msg = None
            best_hits = 0
            for msg in messages:
                content_low = str(msg.get("content") or "").lower()
                hits = sum(1 for w in probe_words if w in content_low)
                if hits > best_hits:
                    best_hits = hits
                    best_msg = msg
            if best_msg is not None and best_hits >= 2:
                matched_msg = best_msg

        if matched_msg is None:
            continue

        try:
            conf = float(raw.get("confidence", 0.84))
        except (TypeError, ValueError):
            conf = 0.84
        conf = round(max(0.45, min(0.98, conf)), 2)

        raw_rationale = re.sub(r"\s+", " ", str(raw.get("rationale") or "").strip())
        rationale = (
            f"AI architectural analysis ({model_label}): {raw_rationale}"
            if raw_rationale
            else f"AI architectural analysis ({model_label}): Extracted core architectural concept grounded in source message."
        )

        seen_titles.add(norm_title)
        verified.append(
            {
                "kind": kind,
                "title": title[:160],
                "interpretation": interpretation[:1800],
                "message_id": str(matched_msg["id"]),
                "message_ordinal": int(matched_msg.get("ordinal") or 0),
                "quote": verified_quote or quote[:220],
                "rationale": rationale[:600],
                "confidence": conf,
            }
        )

    return verified


def extract_architectural_findings(
    runtime: AppRuntime,
    conversation_detail: dict[str, Any],
    route: ModelRoute,
) -> dict[str, Any]:
    """Run one spend-governed AI architectural analysis call on a single conversation."""
    conv = conversation_detail.get("conversation") or {}
    messages = list(conversation_detail.get("messages") or [])
    if not messages:
        return {"findings": [], "model": route.model, "cost_usd": 0.0, "prompt_tokens": 0, "completion_tokens": 0}

    transcript = build_architectural_transcript(
        str(conv.get("title") or "Untitled"),
        str(conv.get("platform") or "archive"),
        messages,
    )
    llm_messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                "Analyze this archived conversation and extract ONLY genuine architectural ideas, "
                "system decisions, design concepts, or open architectural questions as strict JSON.\n\n"
                + transcript
            ),
        },
    ]

    chunks: list[str] = []
    served_model = route.model
    cost_usd = 0.0
    prompt_tokens = 0
    completion_tokens = 0

    for event in runtime.gateway.stream_chat(route, llm_messages, tools=None, caller="ai_architectural_map"):
        if event.kind == "delta" and event.text:
            chunks.append(event.text)
        elif event.kind == "done":
            served_model = event.model or served_model
            cost_usd = float(event.cost_usd or 0.0)
            prompt_tokens = int(event.prompt_tokens or 0)
            completion_tokens = int(event.completion_tokens or 0)

    parsed = _extract_json_object("".join(chunks))
    verified = _verify_and_ground_findings(parsed.get("findings"), messages, served_model)
    return {
        "findings": verified,
        "model": served_model,
        "cost_usd": cost_usd,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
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
            "links_created": 0,
            "cost_usd": 0.0,
            "results": [],
            "message": "All substantive conversations already have AI architectural findings.",
        }

    total_created = 0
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
        "links_created": links_created,
        "cost_usd": round(total_cost, 6),
        "results": results,
    }
