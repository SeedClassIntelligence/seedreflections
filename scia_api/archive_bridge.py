"""Unified data bridge between Phase 1-5 `UnifiedArchiveRepository` and legacy SeedReflections stores.

Ensures conversations imported via SeedBridge, Library Sources (Upload/Paste/Web/API),
or `/api/v2/imports/json` are immediately searchable, readable, and `@`-mentionable inside
the Agentic Workspace, and artifacts drafted in Workspace appear in Library -> Work artifacts.
"""
from __future__ import annotations

from collections import Counter
import re
from typing import Any

import archive_store
import seed_signature
import tenant_archive_store
import workspace_store
from scia_api.deps import AppRuntime
from scia_store.title_clean import clean_conversation_title, is_noisy_title


_INVENTORY_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "have", "your", "what", "when", "where",
    "which", "into", "about", "just", "make", "need", "want", "like", "more", "some", "been",
    "will", "would", "could", "should", "they", "them", "there", "their", "then", "than", "here",
    "chat", "conversation", "thread", "session", "untitled", "help", "code", "file", "files",
    "project", "platform", "system", "update", "check", "test", "build", "create", "review",
    "setup", "work", "working", "using", "issue", "error", "fix", "plan", "guide", "data",
    "agents", "instructions", "prompt", "new", "user", "assistant", "message", "messages",
})


def _sort_conversations(items: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    mode = (sort or "newest").strip().lower()
    if mode == "title_asc":
        return sorted(items, key=lambda c: (str(c.get("title") or "").lower(), -(len(str(c.get("updated_at") or c.get("created_at") or "")))))
    if mode == "title_desc":
        return sorted(items, key=lambda c: str(c.get("title") or "").lower(), reverse=True)
    if mode == "oldest":
        return sorted(items, key=lambda c: (str(c.get("updated_at") or c.get("created_at") or "9999"), str(c.get("title") or "").lower()))
    if mode == "platform":
        return sorted(items, key=lambda c: (str(c.get("platform") or c.get("source_provider") or "").lower(), str(c.get("title") or "").lower()))
    return sorted(items, key=lambda c: (str(c.get("updated_at") or c.get("created_at") or ""), str(c.get("title") or "").lower()), reverse=True)


_PLATFORM_DISPLAY_MAP = {
    "antigravity": "Antigravity",
    "chatgpt": "ChatGPT",
    "openai": "ChatGPT",
    "codex": "Codex",
    "claude": "Claude",
    "claude_code": "Claude Code",
    "claude_cowork": "Claude Cowork",
    "gemini": "Gemini",
    "google_ai_studio": "Google AI Studio",
    "google_takeout": "Google Takeout",
    "perplexity": "Perplexity",
    "grok": "Grok",
    "deepseek": "DeepSeek",
    "browser_clipper": "Browser Clipper",
    "clipper": "Browser Clipper",
    "mcp": "MCP Import",
    "web": "Web Capture",
    "document": "Uploaded Document",
    "paste": "Pasted Thread",
    "exports": "AI Export",
}


def normalize_source_platform(raw_platform: Any) -> str:
    """Return a clean human source-platform label, strictly separate from model names."""
    val = str(raw_platform or "").strip()
    if not val:
        return "Archive"
    low = val.lower().replace("-", "_").replace(" ", "_")
    if low in _PLATFORM_DISPLAY_MAP:
        return _PLATFORM_DISPLAY_MAP[low]
    # Guard against model names accidentally leaking into source_platform
    if low.startswith(("gemini_4_neon", "google/gemini", "qwen/", "openai/gpt", "anthropic/claude", "deepseek/deepseek")):
        return "Archive"
    return val


def extract_original_model(raw: dict[str, Any]) -> str | None:
    """Return original model metadata ONLY when explicitly supplied by the imported source."""
    for key in ("original_model", "default_model_slug", "model_slug", "source_model"):
        v = str(raw.get(key) or "").strip()
        if v and v.lower() not in {"unknown", "none", "auto"}:
            return v[:120]
    raw_json = raw.get("raw_json")
    if isinstance(raw_json, str) and raw_json.startswith("{") and ("model" in raw_json):
        try:
            import json as _json
            parsed = _json.loads(raw_json)
            if isinstance(parsed, dict):
                for key in ("original_model", "default_model_slug", "model_slug", "model"):
                    v = str(parsed.get(key) or "").strip()
                    if v and v.lower() not in {"unknown", "none", "auto"}:
                        return v[:120]
        except Exception:
            pass
    return None


def _normalize_legacy_conversation(raw: dict[str, Any]) -> dict[str, Any]:
    cid = raw.get("conversation_id") or raw.get("id") or ""
    messages_in = raw.get("messages") or []
    messages: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages_in):
        if isinstance(msg, dict):
            messages.append(
                {
                    "ordinal": msg.get("ordinal", msg.get("position", idx)),
                    "role": msg.get("role", "user"),
                    "content": msg.get("content", msg.get("text", "")),
                    "created_at": msg.get("created_at") or msg.get("timestamp") or "",
                }
            )
    raw_plat = raw.get("platform") or raw.get("source_provider") or raw.get("provider") or "archive"
    source_platform = normalize_source_platform(raw_plat)
    original_model = extract_original_model(raw)
    return {
        "conversation_id": cid,
        "id": cid,
        "title": raw.get("title") or "Untitled conversation",
        "source_provider": raw.get("source_provider") or raw.get("platform") or raw.get("provider") or "archive",
        "platform": raw.get("platform") or raw.get("source_provider") or "archive",
        "source_platform": source_platform,
        "original_model": original_model,
        "message_count": int(raw.get("message_count") or len(messages) or 0),
        "created_at": raw.get("created_at") or raw.get("updated_at") or "",
        "updated_at": raw.get("updated_at") or raw.get("created_at") or "",
        "preview": raw.get("preview") or raw.get("snippet") or "",
        "messages": messages,
    }


def list_conversations(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    query: str = "",
    limit: int = 250,
    offset: int = 0,
    sort: str = "newest",
    allowed_ids: set[str] | None = None,
    platform: str = "",
) -> tuple[list[dict[str, Any]], int]:
    """List conversations across `UnifiedArchiveRepository` and (when bridged) legacy archive stores.

    When `allowed_ids` is provided (even if empty — e.g. an isolated Project with 0 assigned chats),
    results are strictly filtered to conversations whose ID is in `allowed_ids`.
    """
    sort_key = (sort or "newest").strip().lower()
    plat_filter = str(platform or "").strip().lower()
    if allowed_ids is not None and len(allowed_ids) == 0:
        return [], 0

    filtering = allowed_ids is not None
    need_full_scan = filtering or sort_key != "newest"
    fetch_cap = 2000 if need_full_scan else min(2000, max(limit + offset, 50))

    primary = runtime.repo.list_conversations(
        workspace_id, query=query, limit=fetch_cap if need_full_scan else limit, offset=0 if need_full_scan else offset, sort=sort_key, platform=plat_filter
    )
    primary_total = runtime.repo.count_conversations(workspace_id, query=query, platform=plat_filter)
    if not runtime.legacy_data_bridge:
        if filtering:
            filtered = [item for item in primary if (item.get("conversation_id") or item.get("id")) in allowed_ids]
            return filtered[offset : offset + limit], len(filtered)
        return primary, primary_total

    # Merge legacy conversations imported via SeedBridge, Upload export, Paste, or Web fetch.
    try:
        if primary_total == 0:
            if workspace_id == "local":
                legacy_items = archive_store.list_conversations(query, limit=fetch_cap, offset=0 if need_full_scan else offset, platform=plat_filter)
                legacy_total = archive_store.count_conversations(query, platform=plat_filter)
            else:
                legacy_items = tenant_archive_store.list_conversations(
                    workspace_id, query, limit=fetch_cap, offset=0 if need_full_scan else offset, platform=plat_filter
                )
                legacy_total = tenant_archive_store.count_conversations(workspace_id, query, platform=plat_filter)
            out: list[dict[str, Any]] = []
            for raw in legacy_items:
                norm = _normalize_legacy_conversation(raw)
                norm.pop("messages", None)
                cid = norm.get("conversation_id") or norm.get("id")
                if filtering and cid not in allowed_ids:
                    continue
                out.append(norm)
            if sort_key != "newest":
                out = _sort_conversations(out, sort_key)
            if filtering:
                return out[offset : offset + limit], len(out)
            if sort_key != "newest":
                return out[offset : offset + limit], max(len(out), int(legacy_total or 0))
            return out[:limit], max(len(out), int(legacy_total or 0))

        if workspace_id == "local":
            legacy_items = archive_store.list_conversations(query, limit=fetch_cap, offset=0, platform=plat_filter)
            legacy_total = archive_store.count_conversations(query, platform=plat_filter)
        else:
            legacy_items = tenant_archive_store.list_conversations(
                workspace_id, query, limit=fetch_cap, offset=0, platform=plat_filter
            )
            legacy_total = tenant_archive_store.count_conversations(workspace_id, query, platform=plat_filter)
    except Exception:
        if filtering:
            filtered = [item for item in primary if (item.get("conversation_id") or item.get("id")) in allowed_ids]
            return filtered[offset : offset + limit], len(filtered)
        return primary, primary_total

    by_id: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for item in primary:
        cid = item.get("conversation_id") or item.get("id")
        if cid and cid not in by_id:
            if filtering and cid not in allowed_ids:
                continue
            norm = dict(item)
            norm.setdefault("id", cid)
            norm.setdefault("platform", norm.get("source_provider") or "archive")
            norm["source_platform"] = normalize_source_platform(norm.get("platform") or norm.get("source_provider"))
            norm["original_model"] = extract_original_model(norm)
            by_id[cid] = norm
            ordered.append(norm)
    extra_legacy = 0
    for raw in legacy_items:
        cid = raw.get("conversation_id") or raw.get("id")
        if cid and cid not in by_id:
            if filtering and cid not in allowed_ids:
                continue
            extra_legacy += 1
            norm = _normalize_legacy_conversation(raw)
            norm.pop("messages", None)
            by_id[cid] = norm
            ordered.append(norm)

    if sort_key != "newest":
        ordered = _sort_conversations(ordered, sort_key)
    if filtering:
        return ordered[offset : offset + limit], len(ordered)
    total = max(len(ordered), primary_total + max(0, legacy_total - (len(legacy_items) - extra_legacy)))
    return ordered[offset : offset + limit], total


def archive_inventory(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    terms: list[str] | None = None,
    allowed_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Compute exact 100%-archive statistics, platform counts, detected project clusters, and exact term counts."""
    all_convs, total = list_conversations(
        runtime, workspace_id, query="", limit=2000, offset=0, sort="newest", allowed_ids=allowed_ids
    )
    by_platform: Counter[str] = Counter()
    dates: list[str] = []
    # Extract recurring project/entity tokens from titles + snippets across the whole archive
    entity_counts: Counter[str] = Counter()
    entity_labels: dict[str, str] = {}
    entity_samples: dict[str, list[str]] = {}
    word_re = re.compile(r"\b[A-Za-z][A-Za-z0-9_-]{2,28}\b")

    for c in all_convs:
        plat = str(c.get("platform") or c.get("source_provider") or "other").strip().lower()
        by_platform[plat] += 1
        dt = str(c.get("updated_at") or c.get("created_at") or "").strip()
        if dt and dt != "—" and len(dt) >= 10:
            dates.append(dt[:10])
        title = str(c.get("title") or "")
        snippet = str(c.get("snippet") or c.get("preview") or "")
        blob = f"{title} {snippet}"
        seen_in_conv: set[str] = set()
        for tok in word_re.findall(blob):
            low = tok.lower()
            if low in _INVENTORY_STOPWORDS or len(low) < 3 or low.isdigit():
                continue
            # Favor uppercase acronyms (SCIA, MIKH, ATMOSPHYRE), CamelCase/mixed case (SeedReflections, LegalTrigger), or title words
            is_named = (tok.isupper() and len(tok) >= 3) or any(ch.isupper() for ch in tok[1:]) or (tok in title and tok[0].isupper())
            if not is_named:
                continue
            if low not in seen_in_conv:
                seen_in_conv.add(low)
                entity_counts[low] += 1
                entity_labels.setdefault(low, tok)
                if len(entity_samples.setdefault(low, [])) < 3 and title:
                    entity_samples[low].append(title[:80])

    top_clusters = []
    for low, cnt in entity_counts.most_common(20):
        if cnt < 2:
            continue
        # Cross-verify exact full-text conversation count across messages too (not just titles/snippets!)
        _, exact_total = list_conversations(runtime, workspace_id, query=entity_labels[low], limit=5, offset=0, allowed_ids=allowed_ids)
        top_clusters.append({
            "name": entity_labels[low],
            "title_or_snippet_hits": cnt,
            "exact_archive_conversations": max(cnt, exact_total),
            "sample_titles": entity_samples.get(low, []),
        })
    top_clusters.sort(key=lambda item: (-item["exact_archive_conversations"], item["name"].lower()))

    term_counts = []
    for raw_term in (terms or [])[:15]:
        t = str(raw_term or "").strip()
        if not t:
            continue
        hits, exact_total = list_conversations(runtime, workspace_id, query=t, limit=6, offset=0, allowed_ids=allowed_ids)
        term_counts.append({
            "term": t,
            "exact_conversation_count": exact_total,
            "sample_conversations": [
                {
                    "title": str(h.get("title") or "Untitled"),
                    "platform": str(h.get("platform") or h.get("source_provider") or "archive"),
                    "date": str(h.get("updated_at") or h.get("created_at") or "")[:10],
                }
                for h in hits[:5]
            ],
        })

    scanned_count = len(all_convs)
    true_total = max(total, scanned_count)
    merged_by_platform = dict(by_platform)
    if allowed_ids is None:
        try:
            ov = merged_overview(runtime, workspace_id)
            if int(ov.get("conversations") or 0) > true_total:
                true_total = int(ov.get("conversations") or 0)
            if ov.get("source_coverage"):
                exact_plats = {
                    str(r.get("provider") or r.get("source_provider") or "unknown").strip().lower(): int(r.get("conversations") or 0)
                    for r in ov["source_coverage"]
                    if int(r.get("conversations") or 0) > 0
                }
                if sum(exact_plats.values()) >= sum(merged_by_platform.values()):
                    merged_by_platform = exact_plats
        except Exception:
            pass
    complete_scan = scanned_count >= true_total

    return {
        "total_conversations": true_total,
        "scanned_conversations": scanned_count,
        "complete_scan": complete_scan,
        "by_platform": dict(Counter(merged_by_platform).most_common()),
        "date_range": {"earliest": min(dates) if dates else "", "latest": max(dates) if dates else ""},
        "top_detected_projects_and_topics": top_clusters[:12],
        "requested_term_counts": term_counts,
        "note": (
            "Total and platform counts reflect exact SQL archive totals; project-topic clusters reflect all conversations."
            if complete_scan
            else f"Total and platform counts reflect all {true_total:,} conversations; topic cluster detection sampled the most recent {scanned_count:,} conversations."
        ),
    }


def clean_noisy_titles(runtime: AppRuntime, workspace_id: str) -> dict[str, int]:
    """Clean boilerplate/clipped conversation titles across primary and bridged legacy stores."""
    primary_stats = runtime.repo.clean_noisy_titles(workspace_id)
    scanned = primary_stats.get("scanned", 0)
    updated = primary_stats.get("updated", 0)
    if not runtime.legacy_data_bridge:
        return {"scanned": scanned, "updated": updated}

    if workspace_id == "local":
        try:
            with archive_store._connect() as conn:
                rows = conn.execute("SELECT id, title, snippet, platform FROM conversations").fetchall()
                for idx, row in enumerate(rows, 1):
                    scanned += 1
                    old_title = str(row["title"] or "")
                    if not is_noisy_title(old_title):
                        continue
                    mrows = conn.execute(
                        "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY ordinal ASC LIMIT 6",
                        (row["id"],),
                    ).fetchall()
                    msgs = [{"role": m["role"], "content": m["content"]} for m in mrows]
                    new_title = clean_conversation_title(
                        old_title,
                        messages=msgs,
                        snippet=str(row["snippet"] or ""),
                        platform=str(row["platform"] or ""),
                        fallback_index=idx,
                    )
                    if new_title and new_title != old_title:
                        conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (new_title, row["id"]))
                        updated += 1
        except Exception:
            pass
    else:
        try:
            tenant_archive_store.initialize()
            with tenant_archive_store._connect() as conn:
                rows = conn.execute(
                    "SELECT id, title, snippet, platform FROM tenant_conversations WHERE workspace_id = ?",
                    (workspace_id,),
                ).fetchall()
                for idx, row in enumerate(rows, 1):
                    scanned += 1
                    old_title = str(row["title"] or "")
                    if not is_noisy_title(old_title):
                        continue
                    mrows = conn.execute(
                        "SELECT role, content FROM tenant_messages WHERE workspace_id = ? AND conversation_id = ? ORDER BY ordinal ASC LIMIT 6",
                        (workspace_id, row["id"]),
                    ).fetchall()
                    msgs = [{"role": m["role"], "content": m["content"]} for m in mrows]
                    new_title = clean_conversation_title(
                        old_title,
                        messages=msgs,
                        snippet=str(row["snippet"] or ""),
                        platform=str(row["platform"] or ""),
                        fallback_index=idx,
                    )
                    if new_title and new_title != old_title:
                        conn.execute(
                            "UPDATE tenant_conversations SET title = ? WHERE id = ? AND workspace_id = ?",
                            (new_title, row["id"], workspace_id),
                        )
                        updated += 1
        except Exception:
            pass
    return {"scanned": scanned, "updated": updated}


def _attach_work_package_to_response(workspace_id: str, conversation_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Attach thread file/artifact inventory, honest coverage, and per-turn attachment badges."""
    try:
        import work_package_store
        wp = work_package_store.get_thread_attachments(workspace_id, conversation_id, include_text=False)
    except Exception:
        return payload
    atts = wp.get("attachments") or []
    cov = wp.get("coverage") or {}
    payload["attachments"] = atts
    payload["attachment_coverage"] = cov
    if isinstance(payload.get("conversation"), dict):
        payload["conversation"]["attachment_coverage"] = cov
    if atts and isinstance(payload.get("messages"), list):
        by_ord: dict[int, list[dict[str, Any]]] = {}
        by_src: dict[str, list[dict[str, Any]]] = {}
        for a in atts:
            ord_val = int(a.get("message_ordinal") if a.get("message_ordinal") is not None else -1)
            if ord_val >= 0:
                by_ord.setdefault(ord_val, []).append(a)
            msrc = str(a.get("message_source_id") or "").strip()
            if msrc:
                by_src.setdefault(msrc, []).append(a)
        for msg in payload["messages"]:
            if not isinstance(msg, dict):
                continue
            ord_val = int(msg.get("ordinal") if msg.get("ordinal") is not None else -1)
            msrc = str(msg.get("source_id") or "").strip()
            linked = list(by_ord.get(ord_val, []))
            seen_ids = {a["id"] for a in linked}
            for a in by_src.get(msrc, []):
                if a["id"] not in seen_ids:
                    linked.append(a)
                    seen_ids.add(a["id"])
            if linked:
                msg["attachments"] = linked
    return payload


def get_conversation(
    runtime: AppRuntime,
    workspace_id: str,
    conversation_id: str,
) -> dict[str, Any] | None:
    found = runtime.repo.get_conversation(workspace_id, conversation_id)
    if found:
        return _attach_work_package_to_response(workspace_id, conversation_id, found)
    if not runtime.legacy_data_bridge:
        return None
    try:
        raw = (
            archive_store.get_conversation(conversation_id)
            if workspace_id == "local"
            else tenant_archive_store.get_conversation(workspace_id, conversation_id)
        )
    except Exception:
        return None
    if not raw:
        return None
    if isinstance(raw.get("conversation"), dict):
        merged = {**raw["conversation"], "messages": raw.get("messages") or []}
        norm = _normalize_legacy_conversation(merged)
        res = {"conversation": {k: v for k, v in norm.items() if k != "messages"}, "messages": norm["messages"], **norm}
        return _attach_work_package_to_response(workspace_id, conversation_id, res)
    return _attach_work_package_to_response(workspace_id, conversation_id, _normalize_legacy_conversation(raw))


def get_conversation_messages_page(
    runtime: AppRuntime,
    workspace_id: str,
    conversation_id: str,
    *,
    offset: int = 0,
    limit: int = 60,
    around_message_id: str | None = None,
) -> dict[str, Any] | None:
    """Fetch a bounded page of messages for long-thread inspection and direct cited-message jumps."""
    page = runtime.repo.get_conversation_messages_page(
        workspace_id,
        conversation_id,
        offset=offset,
        limit=limit,
        around_message_id=around_message_id,
    )
    if page:
        conv = dict(page["conversation"])
        conv.setdefault("platform", conv.get("source_provider") or "archive")
        conv["source_platform"] = normalize_source_platform(conv.get("platform"))
        conv["original_model"] = extract_original_model(conv)
        return _attach_work_package_to_response(workspace_id, conversation_id, {**page, "conversation": conv})
    if not runtime.legacy_data_bridge:
        return None
    try:
        raw = (
            archive_store.get_conversation_messages_page(
                conversation_id, offset=offset, limit=limit, around_message_id=around_message_id
            )
            if workspace_id == "local"
            else tenant_archive_store.get_conversation_messages_page(
                workspace_id, conversation_id, offset=offset, limit=limit, around_message_id=around_message_id
            )
        )
    except Exception:
        return None
    if not raw:
        return None
    conv = dict(raw["conversation"])
    conv["source_platform"] = normalize_source_platform(conv.get("platform"))
    conv["original_model"] = extract_original_model(conv)
    return _attach_work_package_to_response(workspace_id, conversation_id, {**raw, "conversation": conv})


def iter_conversations_with_messages(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    query: str = "",
    batch_size: int = 250,
):
    """Yield `(conversation_meta, messages)` across all matching conversations in bounded batches."""
    seen: set[str] = set()

    # 1. Primary UnifiedArchiveRepository
    offset = 0
    while True:
        batch = runtime.repo.list_conversations(workspace_id, query=query, limit=batch_size, offset=offset)
        if not batch:
            break
        for item in batch:
            cid = str(item.get("conversation_id") or item.get("id") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            detail = runtime.repo.get_conversation(workspace_id, cid)
            if detail:
                yield detail, list(detail.get("messages") or [])
        if len(batch) < batch_size:
            break
        offset += len(batch)

    if not runtime.legacy_data_bridge:
        return

    # 2. Legacy archive_store / tenant_archive_store
    offset = 0
    while True:
        try:
            if workspace_id == "local":
                batch = archive_store.list_conversations(query, limit=batch_size, offset=offset)
            else:
                batch = tenant_archive_store.list_conversations(workspace_id, query, limit=batch_size, offset=offset)
        except Exception:
            break
        if not batch:
            break
        for raw in batch:
            cid = str(raw.get("conversation_id") or raw.get("id") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            detail = get_conversation(runtime, workspace_id, cid)
            if detail:
                yield detail, list(detail.get("messages") or [])
        if len(batch) < batch_size:
            break
        offset += len(batch)


def normalize_artifact(art: dict[str, Any]) -> dict[str, Any]:
    """Ensure every artifact carries both v2 (`kind`, `content_md`) and dashboard (`type`, `content`) keys."""
    out = dict(art)
    aid = out.get("artifact_id") or out.get("id") or ""
    kind = out.get("kind") or out.get("type") or "note"
    content = out.get("content_md") if out.get("content_md") is not None else (out.get("content") or "")
    out["artifact_id"] = aid
    out["kind"] = kind
    out["type"] = kind
    out["content_md"] = content
    out["content"] = content
    out.setdefault("status", "draft")
    out.setdefault("title", "Untitled artifact")
    out.setdefault("content_sha256", seed_signature.content_digest(content))
    if isinstance(out.get("signature"), dict):
        sig = dict(out["signature"])
        sig["status"] = "matches" if sig.get("content_sha256") == out["content_sha256"] else "edited_since"
        out["signature"] = sig
    return out


def list_artifacts(runtime: AppRuntime, workspace_id: str, *, artifact_type: str = "") -> list[dict[str, Any]]:
    primary = [normalize_artifact(a) for a in runtime.repo.list_artifacts(workspace_id)]
    by_id: dict[str, dict[str, Any]] = {a["artifact_id"]: a for a in primary if a.get("artifact_id")}
    ordered: list[dict[str, Any]] = list(primary)

    if runtime.legacy_data_bridge:
        try:
            ws = workspace_store.load_workspace(workspace_id=workspace_id)
            for raw in ws.get("artifacts") or []:
                aid = raw.get("artifact_id")
                if aid and aid not in by_id:
                    norm = normalize_artifact(raw)
                    by_id[aid] = norm
                    ordered.append(norm)
        except Exception:
            pass

    if artifact_type:
        ordered = [a for a in ordered if a.get("type") == artifact_type or a.get("kind") == artifact_type]
    return ordered


def get_artifact(runtime: AppRuntime, workspace_id: str, artifact_id: str) -> dict[str, Any] | None:
    found = runtime.repo.get_artifact(workspace_id, artifact_id)
    if found:
        return normalize_artifact(found)
    if runtime.legacy_data_bridge:
        try:
            ws = workspace_store.load_workspace(workspace_id=workspace_id)
            for raw in ws.get("artifacts") or []:
                if raw.get("artifact_id") == artifact_id:
                    return normalize_artifact(raw)
        except Exception:
            pass
    return None


def sync_artifact_to_legacy(runtime: AppRuntime, workspace_id: str, artifact: dict[str, Any]) -> None:
    """Mirror a saved v2 artifact into `workspace_store` so Library -> Work artifacts stays in sync."""
    if not runtime.legacy_data_bridge:
        return
    try:
        ws = workspace_store.load_workspace(workspace_id=workspace_id)
        artifacts = list(ws.get("artifacts") or [])
        norm = normalize_artifact(artifact)
        entry = {
            "artifact_id": norm["artifact_id"],
            "type": norm["type"],
            "title": norm["title"],
            "status": norm.get("status", "draft"),
            "content": norm["content"],
            "seed_ids": norm.get("seed_ids") or ([norm["seed_id"]] if norm.get("seed_id") else []),
            "conversation_ids": norm.get("conversation_ids") or [],
            "updated_at": norm.get("updated_at") or norm.get("created_at") or "",
            "created_at": norm.get("created_at") or "",
        }
        if isinstance(norm.get("signature"), dict):
            entry["signature"] = norm["signature"]
        replaced = False
        for i, item in enumerate(artifacts):
            if item.get("artifact_id") == norm["artifact_id"]:
                artifacts[i] = {**item, **entry}
                replaced = True
                break
        if not replaced:
            artifacts.insert(0, entry)
        ws["artifacts"] = artifacts
        workspace_store.save_workspace(ws, workspace_id=workspace_id)
    except Exception:
        return


def merged_overview(runtime: AppRuntime, workspace_id: str) -> dict[str, Any]:
    coverage = runtime.repo.source_coverage(workspace_id)
    pending_candidates = runtime.repo.count_candidates(workspace_id, "pending")
    accepted_candidates = runtime.repo.count_candidates(workspace_id, "accepted")

    def _norm_prov(row: dict[str, Any]) -> str:
        raw = str(row.get("platform") or row.get("source_provider") or row.get("provider") or "unknown").strip().lower()
        return raw or "unknown"

    cov_by_provider: dict[str, dict[str, Any]] = {}
    for row in coverage:
        prov = _norm_prov(row)
        slot = cov_by_provider.setdefault(
            prov,
            {
                "source_provider": prov,
                "provider": prov,
                "imports": 0,
                "conversations": 0,
                "messages": 0,
                "unreadable": 0,
                "analyzed": 0,
                "pending": 0,
            },
        )
        slot["imports"] += int(row.get("imports") or 0)
        slot["conversations"] += int(row.get("conversations") or 0)
        slot["messages"] += int(row.get("messages") or 0)
        slot["unreadable"] += int(row.get("unreadable") or 0)
        slot["analyzed"] += int(row.get("analyzed") or 0)
        slot["pending"] += int(row.get("pending") or 0)

    total_conversations = sum(r["conversations"] for r in cov_by_provider.values())
    total_messages = sum(r["messages"] for r in cov_by_provider.values())
    total_unreadable = sum(r["unreadable"] for r in cov_by_provider.values())
    total_analyzed = sum(r["analyzed"] for r in cov_by_provider.values())

    out: dict[str, Any] = {
        "workspace_id": workspace_id,
        "conversations": total_conversations,
        "total": total_conversations,
        "messages": total_messages,
        "unreadable_conversations": total_unreadable,
        "analyzed": total_analyzed,
        "mapped": total_analyzed,
        "unmapped": max(0, total_conversations - total_analyzed),
        "pending_candidates": pending_candidates,
        "pending": pending_candidates,
        "accepted_candidates": accepted_candidates,
        "source_coverage": list(cov_by_provider.values()),
        "seeds": 0,
        "projects": 0,
        "recovered": 0,
        "imports": 0,
    }
    if not runtime.legacy_data_bridge:
        return out

    try:
        ws = workspace_store.load_workspace(workspace_id=workspace_id)
        seeds = ws.get("seeds") or []
        projects = ws.get("projects") or []
        out["seeds"] = len(seeds)
        out["projects"] = len(projects)
        out["recovered"] = sum(
            1 for item in seeds if str(item.get("continuity_status", "")).lower() == "recovered"
        )
        if workspace_id == "local":
            legacy_ov = archive_store.archive_analysis_overview()
            legacy_cov = archive_store.source_coverage()
            out["imports"] = len(archive_store.list_imports())
            out["pending"] = pending_candidates + int(legacy_ov.get("pending_candidates") or 0)
            out["pending_candidates"] = out["pending"]
            legacy_mapped = int(legacy_ov.get("mapped") or 0)
        else:
            legacy_ov = tenant_archive_store.overview(workspace_id)
            legacy_cov = tenant_archive_store.source_coverage(workspace_id)
            out["imports"] = int(legacy_ov.get("imports") or 0)
            out["pending"] = pending_candidates + int(legacy_ov.get("pending") or 0)
            out["pending_candidates"] = out["pending"]
            legacy_mapped = int(legacy_ov.get("mapped") or 0)

        for row in legacy_cov:
            prov = _norm_prov(row)
            slot = cov_by_provider.setdefault(
                prov,
                {
                    "source_provider": prov,
                    "provider": prov,
                    "imports": 0,
                    "conversations": 0,
                    "messages": 0,
                    "unreadable": 0,
                    "analyzed": 0,
                    "pending": 0,
                },
            )
            slot["imports"] += int(row.get("imports") or 0)
            slot["conversations"] += int(row.get("conversations") or 0)
            slot["messages"] += int(row.get("messages") or 0)
            slot["unreadable"] += int(row.get("unreadable") or 0)
            slot["analyzed"] += int(row.get("analyzed") or 0)
            slot["pending"] += int(row.get("pending") or 0)

        merged_cov = list(cov_by_provider.values())
        merged_cov.sort(key=lambda r: (-r["conversations"], r["provider"]))
        out["source_coverage"] = merged_cov
        out["conversations"] = sum(r["conversations"] for r in merged_cov)
        out["total"] = out["conversations"]
        out["messages"] = sum(r["messages"] for r in merged_cov)
        out["unreadable_conversations"] = sum(r["unreadable"] for r in merged_cov)
        out["analyzed"] = max(sum(r["analyzed"] for r in merged_cov), total_analyzed + legacy_mapped)
        out["mapped"] = out["analyzed"]
        out["unmapped"] = max(0, out["conversations"] - out["analyzed"])
    except Exception:
        pass
    return out
