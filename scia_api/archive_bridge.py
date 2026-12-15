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
from scia_api import phrase_search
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
                    "id": msg.get("id"),
                    "source_id": msg.get("source_id"),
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


def _iter_all_conversations(
    runtime: AppRuntime,
    workspace_id: str,
    *,
    query: str = "",
    platform: str = "",
    allowed_ids: set[str] | None = None,
    batch_size: int = 500,
    max_rows: int = 25000,
) -> list[dict[str, Any]]:
    """Paginate across primary + bridged legacy stores with zero 2,000-row silent cap."""
    plat_filter = str(platform or "").strip().lower()
    filtering = allowed_ids is not None
    if filtering and len(allowed_ids) == 0:
        return []

    by_id: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []

    # 1. Paginate UnifiedArchiveRepository
    off = 0
    while len(ordered) < max_rows:
        batch = runtime.repo.list_conversations(
            workspace_id,
            query=query,
            limit=batch_size,
            offset=off,
            sort="newest",
            platform=plat_filter,
        )
        if not batch:
            break
        for item in batch:
            cid = item.get("conversation_id") or item.get("id")
            if not cid or cid in by_id:
                continue
            if filtering and cid not in allowed_ids:
                continue
            norm = dict(item)
            norm.setdefault("id", cid)
            norm.setdefault("conversation_id", cid)
            norm.setdefault("platform", norm.get("source_provider") or "archive")
            norm["source_platform"] = normalize_source_platform(norm.get("platform") or norm.get("source_provider"))
            norm["original_model"] = extract_original_model(norm)
            by_id[cid] = norm
            ordered.append(norm)
        if len(batch) < batch_size:
            break
        off += len(batch)

    if not runtime.legacy_data_bridge:
        return ordered

    # 2. Paginate bridged legacy archive store
    off = 0
    while len(ordered) < max_rows:
        try:
            if workspace_id == "local":
                legacy_batch = archive_store.list_conversations(
                    query, limit=batch_size, offset=off, platform=plat_filter
                )
            else:
                legacy_batch = tenant_archive_store.list_conversations(
                    workspace_id, query, limit=batch_size, offset=off, platform=plat_filter
                )
        except Exception:
            break
        if not legacy_batch:
            break
        for raw in legacy_batch:
            cid = raw.get("conversation_id") or raw.get("id")
            if not cid or cid in by_id:
                continue
            if filtering and cid not in allowed_ids:
                continue
            norm = _normalize_legacy_conversation(raw)
            norm.pop("messages", None)
            by_id[cid] = norm
            ordered.append(norm)
        if len(legacy_batch) < batch_size:
            break
        off += len(legacy_batch)

    return ordered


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

    phrase = phrase_search.literal(query)
    if phrase:
        rows = phrase_search.find(runtime, workspace_id, phrase, platform=plat_filter, allowed_ids=allowed_ids)
        return _sort_conversations(rows, sort_key)[offset:offset+limit], len(rows)
    filtering = allowed_ids is not None
    need_full_scan = filtering or sort_key != "newest" or (offset + limit) > 1500
    if need_full_scan:
        all_rows = _iter_all_conversations(
            runtime,
            workspace_id,
            query=query,
            platform=plat_filter,
            allowed_ids=allowed_ids,
        )
        if sort_key != "newest":
            all_rows = _sort_conversations(all_rows, sort_key)
        return all_rows[offset : offset + limit], len(all_rows)

    fetch_cap = max(limit + offset, 50)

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
    all_convs = _iter_all_conversations(
        runtime, workspace_id, query="", platform="", allowed_ids=allowed_ids
    )
    total = len(all_convs)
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
        top_clusters.append({
            "name": entity_labels[low],
            "title_or_snippet_hits": cnt,
            "match_kind": "title_or_snippet_candidate",
            "sample_titles": entity_samples.get(low, []),
        })
    top_clusters.sort(key=lambda item: (-item["title_or_snippet_hits"], item["name"].lower()))

    term_counts = []
    for raw_term in (terms or [])[:15]:
        t = str(raw_term or "").strip()
        if not t:
            continue
        hits, exact_total = list_conversations(runtime, workspace_id, query='"' + (phrase_search.literal(t) or t) + '"', limit=6, offset=0, allowed_ids=allowed_ids)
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
            "Requested terms count literal message matches. Suggested topics use titles and previews only."
            if complete_scan
            else f"Total and platform counts reflect all {true_total:,} conversations; topic cluster detection sampled the most recent {scanned_count:,} conversations."
        ),
    }


def correlate_concept_across_archive(
    runtime: AppRuntime,
    workspace_id: str,
    topic: str,
    *,
    allowed_ids: set[str] | None = None,
    max_threads: int = 20,
    max_passages_per_thread: int = 2,
) -> dict[str, Any]:
    """Trace how a concept, product, or architecture evolved across platforms with verbatim source citations."""
    clean_topic = re.sub(r"\s+", " ", str(topic or "").strip())
    if not clean_topic:
        return {"topic": "", "total_matching_threads": 0, "threads_analyzed": 0, "evolution_timeline": []}

    bounded_threads = max(1, min(int(max_threads or 20), 40))
    clean_topic = phrase_search.literal(clean_topic) or clean_topic
    matches = phrase_search.find(runtime, workspace_id, clean_topic, allowed_ids=allowed_ids)
    # Sort chronologically so the caller sees how the idea evolved from earliest to latest
    matches.sort(key=lambda c: str(c.get("match_date") or "9999"))
    total_matching = len(matches)

    # Spread selection across earliest, middle, and latest if there are more matches than bounded_threads
    if len(matches) > bounded_threads:
        step = (len(matches)-1) / max(1, bounded_threads-1)
        chosen = [matches[min(len(matches) - 1, int(i * step))] for i in range(bounded_threads)]
    else:
        chosen = matches

    topic_low = clean_topic.lower()
    topic_tokens = [
        tok for tok in re.findall(r"[a-z0-9_-]{3,}", topic_low)
        if tok not in _INVENTORY_STOPWORDS
    ]
    word_re = re.compile(r"\b[A-Za-z][A-Za-z0-9_-]{2,28}\b")
    platform_counts: Counter[str] = Counter()
    co_concepts: Counter[str] = Counter()
    co_labels: dict[str, str] = {}
    timeline_entries: list[dict[str, Any]] = []

    for conv in matches:
        plat = str(conv.get("platform") or conv.get("source_provider") or "archive").strip().lower()
        platform_counts[plat] += 1

    for conv in chosen:
        cid = str(conv.get("conversation_id") or conv.get("id") or "")
        if not cid:
            continue
        msgs = [dict(content=conv["snippet"], id=conv["match_message_id"],
                     role=conv["match_role"], ordinal=conv["match_ordinal"])]
        title = str(conv.get("title") or "Untitled")
        plat = str(conv.get("platform") or conv.get("source_provider") or "archive").strip().lower()
        date_str = str(conv.get("match_date") or "")[:10]

        # Extract co-occurring architectural/project concepts from title + matching messages
        seen_concepts: set[str] = set()
        for tok in word_re.findall(title):
            low = tok.lower()
            if low in _INVENTORY_STOPWORDS or low == topic_low or low in topic_tokens or low.isdigit():
                continue
            if (tok.isupper() and len(tok) >= 3) or any(ch.isupper() for ch in tok[1:]) or tok[0].isupper():
                if low not in seen_concepts:
                    seen_concepts.add(low)
                    co_concepts[low] += 1
                    co_labels.setdefault(low, tok)

        passages: list[dict[str, Any]] = []
        for idx, msg in enumerate(msgs):
            content = str(msg.get("content") or "").strip()
            if not content:
                continue
            low_content = content.lower()
            match = re.search(re.escape(clean_topic), content, re.IGNORECASE)
            if not match:
                continue
            hit_pos = match.start()
            start_i = max(0, hit_pos - 120)
            end_i = min(len(content), hit_pos + len(clean_topic) + 260)
            excerpt = content[start_i:end_i].strip()
            passages.append({
                "message_ordinal": int(msg.get("ordinal") if msg.get("ordinal") is not None else idx),
                "message_id": str(msg.get("id") or ""),
                "role": str(msg.get("role") or "user"),
                "verbatim_excerpt": excerpt,
            })
            for tok in word_re.findall(excerpt):
                low = tok.lower()
                if low in _INVENTORY_STOPWORDS or low == topic_low or low in topic_tokens or low.isdigit():
                    continue
                if (tok.isupper() and len(tok) >= 3) or any(ch.isupper() for ch in tok[1:]):
                    if low not in seen_concepts:
                        seen_concepts.add(low)
                        co_concepts[low] += 1
                        co_labels.setdefault(low, tok)
            if len(passages) >= max_passages_per_thread:
                break

        timeline_entries.append({
            "conversation_id": cid,
            "title": title,
            "platform": plat,
            "date": date_str,
            "message_count": conv["message_count"],
            "verbatim_passages": passages,
        })

    dates = [str(c["match_date"])[:10] for c in matches if c.get("match_date")]
    return {
        "topic": clean_topic,
        "match_kind": "literal_message",
        "scope": "One passage per matching conversation across stored branches. Dates describe matching messages. Authorship and original intent require separate evidence.",
        "total_matching_threads": total_matching,
        "threads_analyzed": len(timeline_entries),
        "platforms_represented": dict(platform_counts.most_common()),
        "cross_platform_bridge": len(platform_counts) >= 2,
        "timeline": {
            "first_seen": min(dates) if dates else "",
            "latest_seen": max(dates) if dates else "",
        },
        "co_occurring_concepts": [
            {"concept": co_labels[low], "shared_threads": cnt}
            for low, cnt in co_concepts.most_common(12)
            if cnt >= 2
        ],
        "evolution_timeline": timeline_entries,
        "grounding_guarantee": "Every excerpt is extracted verbatim from stored source messages with exact message_ordinal.",
    }


def compile_conversation_messages_verbatim(
    runtime: AppRuntime,
    workspace_id: str,
    conversation_id: str,
    *,
    title: str = "",
    ordinals: list[int] | None = None,
    ordinal_start: int | None = None,
    ordinal_end: int | None = None,
    role_filter: str = "assistant",
    heading_filter: str = "",
    include_role_headers: bool | None = None,
    path_positions: bool = False,
    max_messages: int = 200,
) -> dict[str, Any]:
    """Deterministically compile stored conversation messages bit-for-bit verbatim into Markdown.

    Reads directly from SQLite so multi-volume specs or 43-methodology runs can be assembled into
    a saved Workspace artifact or downloadable `.md` file in milliseconds with zero LLM output-token
    cost, zero truncation, and zero paraphrasing.
    """
    found = get_conversation(runtime, workspace_id, str(conversation_id or "").strip())
    if not found:
        raise KeyError("Conversation not found in this workspace.")

    conv_meta = found.get("conversation") if isinstance(found.get("conversation"), dict) else found
    cid = str(conv_meta.get("id") or conv_meta.get("conversation_id") or conversation_id)
    source_title = str(conv_meta.get("title") or "Untitled Conversation")
    platform = str(conv_meta.get("platform") or conv_meta.get("source_platform") or "archive")
    msgs = found.get("messages") or []
    if not msgs:
        raise ValueError("This conversation has no stored messages to compile.")

    norm_role = str(role_filter or "assistant").strip().lower()
    if norm_role not in {"assistant", "user", "all"}:
        norm_role = "assistant"
    h_filter = str(heading_filter or "").strip().lower()

    explicit_set: set[int] | None = None
    if ordinals:
        explicit_set = {int(o) for o in ordinals if isinstance(o, (int, float)) or str(o).lstrip("-").isdigit()}
    start_ord = int(ordinal_start) if ordinal_start is not None else None
    end_ord = int(ordinal_end) if ordinal_end is not None else None
    if start_ord is not None and end_ord is not None and end_ord < start_ord:
        start_ord, end_ord = end_ord, start_ord

    selected: list[tuple[int, str, str]] = []
    for idx, m in enumerate(msgs):
        ord_val = int(m.get("ordinal") if m.get("ordinal") is not None else idx)
        if explicit_set is not None:
            if ord_val not in explicit_set:
                continue
        else:
            position = idx if path_positions else ord_val
            if start_ord is not None and position < start_ord:
                continue
            if end_ord is not None and position > end_ord:
                continue
        m_role = str(m.get("role") or "user").strip().lower()
        is_assist = m_role in {"assistant", "model", "chatgpt", "claude", "gemini"}
        if norm_role == "assistant" and not is_assist:
            continue
        if norm_role == "user" and is_assist:
            continue
        raw_content = str(m.get("content") or "")
        if not raw_content.strip():
            continue
        if h_filter and h_filter not in raw_content.lower():
            continue
        selected.append((ord_val, "assistant" if is_assist else "user", raw_content))
        if len(selected) >= max(1, min(int(max_messages or 200), 500)):
            break

    if not selected:
        raise ValueError(
            "No messages matched the requested ordinal range/role/filter in this conversation."
        )

    doc_title = str(title or "").strip()
    if not doc_title:
        first_ord, last_ord = selected[0][0], selected[-1][0]
        doc_title = f"{source_title} — Verbatim Compilation (Ordinals {first_ord}–{last_ord})"

    show_role_headers = (
        bool(include_role_headers)
        if include_role_headers is not None
        else (norm_role == "all")
    )

    used_ordinals = [item[0] for item in selected]
    titles_preview: list[str] = []
    body_blocks: list[str] = []
    total_words = 0

    for ord_val, role_label, raw_content in selected:
        total_words += len(raw_content.split())
        first_line = ""
        for ln in raw_content.splitlines():
            s = ln.strip().lstrip("#").strip()
            if s:
                first_line = s[:120]
                break
        titles_preview.append(f"[{ord_val}] {first_line}" if first_line else f"[{ord_val}] ({role_label})")
        if show_role_headers:
            speaker = "You" if role_label == "user" else platform.title()
            body_blocks.append(f"<!-- source_ordinal: {ord_val} -->\n### Message #{ord_val + 1} · {speaker}\n\n{raw_content}")
        else:
            body_blocks.append(f"<!-- source_ordinal: {ord_val} -->\n{raw_content}")

    ord_span = f"{used_ordinals[0]}–{used_ordinals[-1]}" if len(used_ordinals) > 1 else str(used_ordinals[0])
    header_lines = [
        f"# {doc_title}",
        "",
        f"- **Source Conversation:** {source_title} ({platform})",
        f"- **Messages Compiled:** {len(selected)} verbatim ({norm_role} · ordinals {ord_span})",
        f"- **Total Words:** {total_words:,}",
        "- **Provenance:** Assembled bit-for-bit verbatim directly from stored source messages (zero AI paraphrasing or compression).",
        "",
        "---",
        "",
    ]
    content_md = "\n".join(header_lines) + "\n\n---\n\n".join(body_blocks) + "\n"
    return {
        "conversation_id": cid,
        "source_title": source_title,
        "platform": platform,
        "title": doc_title,
        "content_md": content_md,
        "compiled_count": len(selected),
        "ordinals": used_ordinals,
        "word_count": total_words,
        "char_count": len(content_md),
        "titles_preview": titles_preview[:60],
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
            if ord_val >= 0 and not a.get("message_source_id"):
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
    branch: str | None = None,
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
                conversation_id, offset=offset, limit=limit, around_message_id=around_message_id, branch=branch
            )
            if workspace_id == "local"
            else tenant_archive_store.get_conversation_messages_page(
                workspace_id, conversation_id, offset=offset, limit=limit, around_message_id=around_message_id, branch=branch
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
