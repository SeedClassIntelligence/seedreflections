"""Archive conversations, full-text search, async imports, sources, and overview."""
from __future__ import annotations

import base64
from collections import Counter
import io
import json
import os
import re
import tempfile
import import_queue
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import archive_store
import clipper_pair_store
import tenant_archive_store
import work_package_store
from scia_api import archive_bridge, readable_export
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2", tags=["archive"])

from scia_api.routers.knowledge import router as knowledge_router
router.include_router(knowledge_router)

MAX_UPLOAD_BYTES = int(os.environ.get("SEED_REFLECTIONS_MAX_UPLOAD_BYTES", str(4 * 1024 * 1024 * 1024)))
MAX_ATTACHMENT_BYTES = int(os.environ.get("SEED_REFLECTIONS_MAX_ATTACHMENT_BYTES", str(100 * 1024 * 1024)))
HOSTED_STORAGE_BYTES = int(os.environ.get("SEED_REFLECTIONS_HOSTED_STORAGE_BYTES", str(5 * 1024 * 1024 * 1024)))
STREAM_CHUNK_BYTES = 256 * 1024

STORAGE_PLAN_TIERS: dict[str, dict[str, Any]] = {
    "FREE_5GB": {
        "id": "FREE_5GB",
        "label": "Starter · 5 GB",
        "limit_bytes": 5 * 1024 * 1024 * 1024,
        "monthly_usd": 0,
        "description": "Default hosted archive quota covering preserved exports and attachment blobs.",
    },
    "PRO_25GB": {
        "id": "PRO_25GB",
        "label": "Pro Archive · 25 GB",
        "limit_bytes": 25 * 1024 * 1024 * 1024,
        "monthly_usd": 12,
        "description": "Expanded hosted capacity for multi-year AI exports, PDFs, and work packages.",
    },
    "STUDIO_100GB": {
        "id": "STUDIO_100GB",
        "label": "Studio Vault · 100 GB",
        "limit_bytes": 100 * 1024 * 1024 * 1024,
        "monthly_usd": 39,
        "description": "High-volume archive storage for full Google Takeout, multi-platform archives, and teams.",
    },
}


def _resolve_hosted_storage_plan(limit_bytes: int) -> dict[str, Any]:
    """Identify the matching storage plan tier for a configured hosted byte ceiling."""
    for tier in STORAGE_PLAN_TIERS.values():
        if int(tier["limit_bytes"]) == int(limit_bytes):
            return dict(tier)
    gb = round(limit_bytes / (1024 * 1024 * 1024), 2)
    return {
        "id": "CUSTOM",
        "label": f"Custom · {gb:g} GB",
        "limit_bytes": int(limit_bytes),
        "monthly_usd": None,
        "description": "Custom hosted workspace storage limit configured on this server.",
    }


def _normalize_legacy_job(job: dict[str, Any]) -> dict[str, Any]:
    out = dict(job)
    out.setdefault("job_id", out.get("id"))
    return out


@router.get("/conversations")
def list_conversations(
    q: str = Query(default="", max_length=300),
    limit: int = Query(default=250, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="newest", pattern="^(newest|oldest|title_asc|title_desc|platform)$"),
    project_id: str = Query(default="", max_length=120),
    platform: str = Query(default="", max_length=64),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    allowed_ids: set[str] | None = None
    pid = project_id.strip()
    plat = platform.strip().lower()
    if pid:
        from scia_api.routers.projects import get_project_store
        allowed_ids = get_project_store(runtime).list_conversation_ids(session.workspace_id, pid)
    items, total = archive_bridge.list_conversations(
        runtime, session.workspace_id, query=q, limit=limit, offset=offset, sort=sort, allowed_ids=allowed_ids, platform=plat
    )
    source_facets: dict[str, int] = {}
    archive_total = total
    try:
        ov = archive_bridge.merged_overview(runtime, session.workspace_id)
        source_facets = {
            str(r.get("provider") or r.get("source_provider") or "unknown").lower(): int(r.get("conversations") or 0)
            for r in (ov.get("source_coverage") or [])
            if int(r.get("conversations") or 0) > 0
        }
        archive_total = max(total, int(ov.get("conversations") or 0))
    except Exception:
        source_facets = {}
    return {
        "conversations": items,
        "total": total,
        "archive_total": archive_total,
        "limit": limit,
        "offset": offset,
        "sort": sort,
        "platform": plat or None,
        "project_id": pid or None,
        "source_facets": source_facets,
        "has_more": (offset + len(items)) < total,
    }


@router.post("/conversations/clean-titles")
def clean_conversation_titles(
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Retroactively normalize boilerplate or clipped conversation titles in the caller's workspace."""
    stats = archive_bridge.clean_noisy_titles(runtime, session.workspace_id)
    updated = int(stats.get("updated", 0))
    return {"ok": True, "cleaned": updated, "updated": updated, "scanned": int(stats.get("scanned", 0))}


def _stream_and_cleanup_file(path: Path, chunk_size: int = 256 * 1024):
    try:
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(chunk_size)
                if not chunk:
                    break
                yield chunk
    finally:
        path.unlink(missing_ok=True)


@router.get("/conversations/export")
def export_readable_library(
    format: str = Query(default="zip", pattern="^(zip|md)$"),
    q: str = Query(default="", max_length=300),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Export matching workspace conversations as a human-readable offline HTML+Markdown ZIP or Markdown book."""
    convs_iter = archive_bridge.iter_conversations_with_messages(runtime, session.workspace_id, query=q)
    slug_suffix = f"-{readable_export.safe_slug(q, fallback='filtered', max_len=32)}" if q.strip() else ""
    if format == "md":
        out_path = readable_export.build_readable_library_markdown_file(convs_iter, query=q.strip())
        filename = f"seedreflections-readable-library{slug_suffix}.md"
        return StreamingResponse(
            _stream_and_cleanup_file(out_path),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    out_path = readable_export.build_readable_library_zip(convs_iter, query=q.strip())
    filename = f"seedreflections-readable-library{slug_suffix}.zip"
    return StreamingResponse(
        _stream_and_cleanup_file(out_path),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/conversations/{conversation_id}/export")
def export_readable_conversation(
    conversation_id: str,
    format: str = Query(default="html", pattern="^(html|md)$"),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Export a single conversation as standalone printable HTML (Save as PDF) or clean Markdown."""
    found = archive_bridge.get_conversation(runtime, session.workspace_id, conversation_id)
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv = found.get("conversation") if isinstance(found.get("conversation"), dict) else found
    messages = list(found.get("messages") or [])
    slug = readable_export.safe_slug(str(conv.get("title") or ""), fallback="conversation")
    if format == "md":
        content = readable_export.render_conversation_markdown(conv, messages)
        return Response(
            content=content.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{slug}.md"'},
        )
    content = readable_export.render_conversation_html(conv, messages)
    return Response(
        content=content.encode("utf-8"),
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{slug}.html"'},
    )


@router.get("/conversations/{conversation_id}/messages")
def get_conversation_messages_page(
    conversation_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=60, ge=1, le=250),
    branch: str | None = Query(default=None, max_length=256),
    around_message_id: str | None = Query(default=None, max_length=160),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    found = archive_bridge.get_conversation_messages_page(
        runtime,
        session.workspace_id,
        conversation_id,
        offset=offset,
        limit=limit,
        around_message_id=around_message_id,
        branch=branch,
    )
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return found


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    found = archive_bridge.get_conversation(runtime, session.workspace_id, conversation_id)
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return found


_CLUSTER_STOPWORDS = {
    "about", "after", "again", "against", "almost", "along", "already", "also", "always", "another",
    "archive", "around", "attached", "based", "because", "before", "being", "between", "build",
    "building", "change", "chat", "claude", "chatgpt", "check", "code", "could", "create", "creating",
    "conversation", "conversations", "current", "data", "detail", "detailed", "different", "document",
    "draft", "email", "every", "everything", "exploring", "file", "files", "first", "follow", "from",
    "gemini", "general", "getting", "going", "good", "great", "guide", "have", "having", "help",
    "here", "history", "how", "idea", "ideas", "image", "import", "imported", "info", "information",
    "into", "issue", "just", "keep", "know", "like", "line", "list", "little", "looking", "make",
    "making", "many", "maybe", "message", "messages", "more", "most", "much", "need", "needs",
    "next", "note", "notes", "only", "open", "other", "over", "overview", "page", "part", "please",
    "plan", "planning", "post", "project", "question", "questions", "quick", "read", "reading",
    "really", "request", "requesting", "review", "right", "same", "search", "section", "send",
    "session", "setup", "should", "show", "simple", "site", "some", "something", "source", "start",
    "starting", "step", "steps", "still", "strategy", "summary", "system", "take", "talk", "text",
    "than", "that", "their", "them", "then", "there", "these", "they", "thing", "things", "think",
    "this", "those", "thread", "through", "time", "title", "today", "together", "tool", "tools",
    "topic", "turn", "under", "understand", "unnamed", "untitled", "update", "upload", "used",
    "user", "using", "very", "want", "what", "when", "where", "which", "while", "will", "with",
    "without", "work", "working", "would", "write", "writing", "your", "yourself",
}


def _discover_project_clusters(conversations: list[dict[str, Any]], max_clusters: int = 12) -> list[dict[str, Any]]:
    """Deterministically group a user's conversations into meaningful thematic Project clusters."""
    term_convs: dict[str, list[dict[str, Any]]] = {}
    for conv in conversations:
        title = str(conv.get("title") or "").strip()
        if not title or re.fullmatch(r"conversation\s+\d+", title, flags=re.IGNORECASE):
            continue
        tokens = [
            tok for tok in re.findall(r"[a-z0-9][a-z0-9\-]{2,}", title.lower())
            if tok not in _CLUSTER_STOPWORDS and not tok.isdigit()
        ]
        seen_terms: set[str] = set()
        # Prefer informative bigrams first, then strong single terms
        for i in range(len(tokens) - 1):
            bg = f"{tokens[i]} {tokens[i + 1]}"
            if bg not in seen_terms:
                seen_terms.add(bg)
                term_convs.setdefault(bg, []).append(conv)
        for tok in tokens:
            if len(tok) >= 4 and tok not in seen_terms:
                seen_terms.add(tok)
                term_convs.setdefault(tok, []).append(conv)

    # Score candidate themes: bigrams get a 1.6x boost so "seed signature" beats generic single words
    scored: list[tuple[float, str, list[dict[str, Any]]]] = []
    for term, matched in term_convs.items():
        if len(matched) < 2:
            continue
        is_bigram = " " in term
        score = len(matched) * (1.6 if is_bigram else 1.0)
        scored.append((score, term, matched))
    scored.sort(key=lambda x: (-x[0], -len(x[2]), x[1]))

    clusters: list[dict[str, Any]] = []
    claimed_ids: set[str] = set()
    used_words: set[str] = set()

    for _score, term, matched in scored:
        if len(clusters) >= max_clusters:
            break
        term_words = set(term.split())
        # Skip single-word clusters already represented by a stronger bigram
        if len(term_words) == 1 and term in used_words:
            continue
        fresh = [c for c in matched if str(c.get("conversation_id") or c.get("id")) not in claimed_ids]
        if len(fresh) < 2 and len(matched) < 3:
            continue
        chosen = fresh if len(fresh) >= 2 else matched
        for c in chosen:
            cid = str(c.get("conversation_id") or c.get("id") or "")
            if cid:
                claimed_ids.add(cid)
        used_words.update(term_words)
        pretty_name = " ".join(w.upper() if len(w) <= 4 and any(ch.isdigit() for ch in w) else w.title() for w in term.split())
        platforms = sorted({str(c.get("platform") or c.get("source_provider") or "archive").lower() for c in matched})
        msg_total = sum(int(c.get("message_count") or c.get("depth") or 0) for c in matched)
        samples = [
            {
                "conversation_id": str(c.get("conversation_id") or c.get("id") or ""),
                "title": str(c.get("title") or "Untitled"),
                "platform": str(c.get("platform") or c.get("source_provider") or "archive"),
                "message_count": int(c.get("message_count") or c.get("depth") or 0),
                "preview": str(c.get("preview") or c.get("snippet") or "")[:160],
            }
            for c in matched[:4]
        ]
        clusters.append(
            {
                "slug": readable_export.safe_slug(term, fallback="project", max_len=48),
                "name": pretty_name,
                "query": term,
                "conversation_count": len(matched),
                "message_count": msg_total,
                "platforms": platforms,
                "sample_conversations": samples,
            }
        )
    return clusters


@router.get("/projects/discover")
def discover_project_clusters(
    limit: int = Query(default=12, ge=1, le=24),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Auto-discover thematic Project clusters from the authenticated workspace's conversation history."""
    convs, total = archive_bridge.list_conversations(runtime, session.workspace_id, query="", limit=1000, offset=0)
    clusters = _discover_project_clusters(convs, max_clusters=limit)
    return {
        "clusters": clusters,
        "scanned_conversations": len(convs),
        "total_conversations": total,
        "complete_scan": len(convs) >= total,
    }


@router.get("/overview")
def overview(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    return archive_bridge.merged_overview(runtime, session.workspace_id)


@router.get("/storage/quota")
def workspace_storage_quota(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Return live workspace storage usage, active plan tier, and expansion tiers (fail-closed in hosted mode)."""
    ws_id = session.workspace_id
    tiers = list(STORAGE_PLAN_TIERS.values())
    if ws_id == "local" or runtime.mode == "local":
        try:
            blob_bytes = work_package_store.workspace_blob_bytes(ws_id)
        except Exception:
            blob_bytes = 0
        return {
            "mode": "local",
            "plan_tier": "LOCAL_UNLIMITED",
            "plan_label": "Local Desktop · Disk Capacity",
            "used_bytes": blob_bytes,
            "source_bytes": 0,
            "attachment_blob_bytes": blob_bytes,
            "limit_bytes": None,
            "remaining_bytes": None,
            "percent_used": 0.0,
            "status": "ok",
            "fail_closed": False,
            "available_tiers": tiers,
        }

    try:
        u = tenant_archive_store.usage(ws_id)
        if not isinstance(u, dict) or "source_bytes" not in u:
            raise work_package_store.StorageUsageUnavailableError("Workspace usage record is incomplete")
        source_bytes = int(u["source_bytes"])
        blob_bytes = (
            int(u["attachment_blob_bytes"])
            if "attachment_blob_bytes" in u
            else work_package_store.workspace_blob_bytes(ws_id)
        )
        if source_bytes < 0 or blob_bytes < 0:
            raise work_package_store.StorageUsageUnavailableError("Workspace usage returned negative bytes")
        used_bytes = source_bytes + blob_bytes
    except work_package_store.StorageUsageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Unable to verify hosted workspace storage usage: {exc}",
        ) from None

    limit_bytes = int(HOSTED_STORAGE_BYTES)
    plan = _resolve_hosted_storage_plan(limit_bytes)
    remaining_bytes = max(0, limit_bytes - used_bytes)
    pct = round(min(100.0, (used_bytes / limit_bytes) * 100.0), 2) if limit_bytes > 0 else 100.0
    if used_bytes >= limit_bytes:
        status = "full"
    elif pct >= 90.0:
        status = "critical"
    elif pct >= 70.0:
        status = "warning"
    else:
        status = "ok"

    return {
        "mode": "hosted",
        "plan_tier": plan["id"],
        "plan_label": plan["label"],
        "used_bytes": used_bytes,
        "source_bytes": source_bytes,
        "attachment_blob_bytes": blob_bytes,
        "limit_bytes": limit_bytes,
        "remaining_bytes": remaining_bytes,
        "percent_used": pct,
        "status": status,
        "fail_closed": True,
        "available_tiers": tiers,
    }


def _hosted_storage_used_bytes(workspace_id: str) -> int:
    """Fail-closed hosted storage usage lookup (preserved source files + distinct attachment blobs)."""
    if workspace_id == "local":
        return 0
    try:
        return work_package_store.hosted_storage_used_bytes(workspace_id)
    except work_package_store.StorageUsageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


def _enforce_hosted_storage_quota(workspace_id: str, bytes_needed: int) -> None:
    """Reject hosted writes before touching disk when adding `bytes_needed` would exceed HOSTED_STORAGE_BYTES."""
    if workspace_id == "local" or bytes_needed <= 0:
        return
    try:
        work_package_store.enforce_hosted_storage_quota(
            workspace_id, bytes_needed, limit_bytes=HOSTED_STORAGE_BYTES
        )
    except work_package_store.StorageQuotaExceededError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except work_package_store.StorageUsageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


class TransferStart(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0, le=MAX_UPLOAD_BYTES)
    manifest: str = Field(pattern="^[0-9a-f]{64}$")


def _space(ws):
    return MAX_UPLOAD_BYTES if ws == "local" else HOSTED_STORAGE_BYTES - _hosted_storage_used_bytes(ws)


@router.post("/imports/parts")
def start_transfer(body: TransferStart, session: SessionContext = Depends(require_editor)):
    from scia_api import upload_parts
    ws = session.workspace_id
    return upload_parts.begin(ws, body.filename, body.size, body.manifest, _space(ws))


@router.post("/imports/parts/{key}")
async def receive_part(key: str, request: Request, offset: int = Query(ge=0),
                       digest: str = Query(pattern="^[0-9a-f]{64}$"),
                       session: SessionContext = Depends(require_editor),
                       runtime: AppRuntime = Depends(get_runtime)):
    from scia_api import upload_parts
    from starlette.concurrency import run_in_threadpool
    ws = session.workspace_id
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > upload_parts.PART:
            raise HTTPException(413, "Chunk too large")
        data.extend(block)
    result = await run_in_threadpool(lambda: upload_parts.accept(ws, key, offset, digest, data, _space(ws)))
    if result["job_id"]:
        import_queue.resume(runtime.event_bus)
    return result


@router.post("/imports/upload", status_code=202)
async def import_document_upload(
    file: UploadFile = File(...),
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Stream any supported export/document (JSON, PDF, DOCX, XLSX, ZIP, TXT, etc.) to disk and queue import."""
    filename = Path(file.filename or "export.json").name or "export.json"
    suffix = Path(filename).suffix[:16]
    ws_id = session.workspace_id

    max_allowed = MAX_UPLOAD_BYTES
    if ws_id != "local":
        used = _hosted_storage_used_bytes(ws_id)
        remaining = max(0, HOSTED_STORAGE_BYTES - used)
        if remaining <= 0:
            raise HTTPException(
                status_code=413,
                detail="Workspace storage quota exceeded",
            )
        max_allowed = min(max_allowed, remaining)

    tmp_path: Path | None = None
    total_bytes = 0
    try:
        fd, raw_path = tempfile.mkstemp(dir=import_queue.directory(), prefix="sr_upload_", suffix=suffix)
        tmp_path = Path(raw_path)
        with os.fdopen(fd, "wb") as out_f:
            while True:
                chunk = await file.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_allowed:
                    raise HTTPException(
                        status_code=413,
                        detail="Upload exceeds the configured size or workspace storage limit",
                    )
                out_f.write(chunk)
            out_f.flush()
            os.fsync(out_f.fileno())
        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise

    try:
        job_id = import_queue.enqueue(ws_id, filename, tmp_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    import_queue.resume(runtime.event_bus)
    return {"status": "accepted", "job_id": job_id}


@router.post("/imports/json", status_code=202)
async def import_json_upload(
    file: UploadFile = File(...),
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    job_id, _future = runtime.worker.submit_import_json(
        session.workspace_id, raw_bytes, filename=file.filename or "export.json"
    )
    return {"job_id": job_id, "status": "queued"}


@router.get("/imports/jobs")
def list_import_jobs(
    limit: int = Query(default=25, ge=1, le=100),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    ws_id = session.workspace_id
    primary_jobs = runtime.worker.list_import_jobs(ws_id, limit=limit)
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in primary_jobs:
        jid = str(item.get("id") or item.get("job_id") or "")
        if jid:
            seen_ids.add(jid)
        merged.append(item)

    legacy_imports: list[dict[str, Any]] = []
    if runtime.legacy_data_bridge:
        try:
            legacy_jobs = (
                archive_store.list_import_jobs(limit=limit)
                if ws_id == "local"
                else tenant_archive_store.list_import_jobs(ws_id)
            )
            for lj in legacy_jobs:
                jid = str(lj.get("id") or "")
                if jid and jid not in seen_ids:
                    seen_ids.add(jid)
                    merged.append(_normalize_legacy_job(lj))
            legacy_imports = (
                archive_store.list_imports(limit=limit)
                if ws_id == "local"
                else tenant_archive_store.list_imports(ws_id, limit=limit)
            )
        except Exception:
            pass

    merged.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return {"jobs": merged[:limit], "imports": legacy_imports[:limit]}


@router.get("/imports/jobs/{job_id}")
def get_import_job(
    job_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    ws_id = session.workspace_id
    job = runtime.worker.get_import_job(ws_id, job_id)
    if job:
        return job
    try:
        legacy_job = (
            archive_store.get_import_job(job_id)
            if ws_id == "local"
            else tenant_archive_store.get_import_job(ws_id, job_id)
        )
        if legacy_job:
            return _normalize_legacy_job(legacy_job)
    except Exception:
        pass
    raise HTTPException(status_code=404, detail="Import job not found")


@router.get("/sources/{source_file_id}")
def download_source(
    source_file_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    try:
        data = runtime.repo.get_source_bytes(session.workspace_id, source_file_id)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from None
    if data is None:
        raise HTTPException(status_code=404, detail="Source file not found")
    return Response(content=data, media_type="application/octet-stream")


_REPO_ROOT = Path(__file__).resolve().parents[2]
_EXTENSION_DIR = _REPO_ROOT / "extension"


@router.get("/extension/download")
def download_browser_clipper_extension():
    """Package the MIT-licensed SeedReflections Capture Chrome/Edge extension as a ready-to-load ZIP."""
    if not _EXTENSION_DIR.is_dir() or not (_EXTENSION_DIR / "manifest.json").is_file():
        raise HTTPException(status_code=404, detail="Browser Clipper extension package not found")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(_EXTENSION_DIR.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(_EXTENSION_DIR).as_posix()
            if any(part.startswith(".") or part == "__pycache__" for part in path.relative_to(_EXTENSION_DIR).parts):
                continue
            if rel.lower() == "readme.md":
                continue
            zf.write(path, arcname=rel)
    version = "0.7.1"
    try:
        version = str(json.loads((_EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8")).get("version") or version).strip()
    except Exception:
        pass
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="seedreflections-browser-clipper-v{version}.zip"',
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )


class ClipperPairApproveBody(BaseModel):
    code: str = Field(..., min_length=6, max_length=32)
    name: str = Field(default="SeedReflections Capture (Browser)", max_length=80)


class ClipperPairPollBody(BaseModel):
    code: str = Field(..., min_length=6, max_length=32)
    poll_secret: str = Field(..., min_length=12, max_length=200)


@router.post("/integrations/clipper-pair/start")
def start_clipper_pair(request: Request, runtime: AppRuntime = Depends(get_runtime)):
    """Start a 10-minute 1-click Browser Clipper pairing flow (zero manual token copy-paste)."""
    if runtime.public_origin:
        origin = runtime.public_origin.rstrip("/")
    else:
        scheme = request.url.scheme or "http"
        host = request.headers.get("host") or "127.0.0.1:8476"
        origin = f"{scheme}://{host}"
    return clipper_pair_store.start_pair(origin)


@router.post("/integrations/clipper-pair/approve")
def approve_clipper_pair(
    body: ClipperPairApproveBody,
    session: SessionContext = Depends(require_editor),
):
    """Approve a pending Browser Clipper pairing code inside the user's signed-in SeedReflections session."""
    import server as legacy_server

    try:
        created = legacy_server.create_api_integration(
            session.workspace_id,
            body.name,
            "browser_extension",
        )
        res = clipper_pair_store.approve_pair(
            body.code,
            session.workspace_id,
            created["token"],
            integration_id=str(created.get("id") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"approved": True, "code": res["code"], "integration_id": res["integration_id"]}


@router.post("/integrations/clipper-pair/poll")
def poll_clipper_pair(body: ClipperPairPollBody):
    """Single-use poll for the Browser Clipper extension to collect its approved token automatically."""
    result = clipper_pair_store.poll_pair(body.code, body.poll_secret)
    if result["status"] in {"invalid", "expired"}:
        raise HTTPException(status_code=410 if result["status"] == "expired" else 400, detail="Pairing session is invalid or expired.")
    return result


class DeduplicateBody(BaseModel):
    dry_run: bool = True


@router.post("/archive/deduplicate")
def deduplicate_archive(
    body: DeduplicateBody,
    session: SessionContext = Depends(require_editor),
):
    """Preview (dry_run=true) or remove exact duplicate uploaded documents and superseded clipper stubs."""
    if session.workspace_id == "local":
        return {"dry_run": body.dry_run, "duplicate_count": 0, "removed_count": 0, "items": []}
    return tenant_archive_store.deduplicate_exact_duplicates(session.workspace_id, dry_run=body.dry_run)


# ─────────────────────────────────────────────────────────────────────────────
# Work-Package Thread Attachments & Recovery Endpoints
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/conversations/{conversation_id}/attachments")
def list_conversation_attachments(
    conversation_id: str,
    include_text: bool = Query(default=False),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """List every uploaded file, pasted doc, and AI-generated artifact linked to a thread with honest coverage."""
    found = archive_bridge.get_conversation(runtime, session.workspace_id, conversation_id)
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return work_package_store.get_thread_attachments(
        session.workspace_id, conversation_id, include_text=include_text
    )


class CompileMessagesBody(BaseModel):
    path_positions: bool = False
    title: str = Field(default="", max_length=240)
    ordinal_start: int | None = Field(default=None, ge=0)
    ordinal_end: int | None = Field(default=None, ge=0)
    ordinals: list[int] | None = None
    role: str = Field(default="assistant", pattern="^(assistant|user|all)$")
    heading_filter: str = Field(default="", max_length=200)
    include_role_headers: bool | None = None
    kind: str = Field(default="report", pattern="^(report|plan|brief|note)$")
    download: bool = Field(default=False)
    project_id: str | None = Field(default=None, max_length=120)


@router.post("/conversations/{conversation_id}/compile-artifact")
def compile_conversation_artifact(
    conversation_id: str,
    body: CompileMessagesBody,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Deterministically compile a range of messages bit-for-bit verbatim into a Workspace Artifact or Markdown download."""
    try:
        compiled = archive_bridge.compile_conversation_messages_verbatim(
            runtime,
            session.workspace_id,
            conversation_id,
            title=body.title,
            ordinals=body.ordinals,
            ordinal_start=body.ordinal_start,
            path_positions=body.path_positions,
            ordinal_end=body.ordinal_end,
            role_filter=body.role,
            heading_filter=body.heading_filter,
            include_role_headers=body.include_role_headers,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    if body.download:
        safe_base = re.sub(r"[^a-zA-Z0-9._-]+", "-", compiled["title"]).strip("-")[:80] or "verbatim-compilation"
        return Response(
            content=compiled["content_md"].encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_base}.md"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    if not body.download and str(getattr(session, "role", "owner") or "owner").lower() == "viewer":
        raise HTTPException(status_code=403, detail="Viewer role can download Markdown but cannot save new workspace artifacts.")

    saved = runtime.repo.save_artifact(
        session.workspace_id,
        kind=body.kind,
        title=compiled["title"],
        content_md=compiled["content_md"],
        created_by="user",
        project_id=body.project_id,
        evidence_manifest=[
            {
                "conversation_id": compiled["conversation_id"],
                "title": compiled["source_title"],
                "ordinals": compiled["ordinals"],
            }
        ],
    )
    norm = archive_bridge.normalize_artifact(saved)
    archive_bridge.sync_artifact_to_legacy(runtime, session.workspace_id, norm)
    return {
        "saved": True,
        "verbatim": True,
        "artifact": norm,
        "artifact_id": norm["artifact_id"],
        "title": norm["title"],
        "compiled_count": compiled["compiled_count"],
        "ordinals": compiled["ordinals"],
        "word_count": compiled["word_count"],
        "char_count": compiled["char_count"],
        "titles_preview": compiled["titles_preview"],
    }


@router.get("/conversations/{conversation_id}/attachments/{attachment_id}/download")
def download_conversation_attachment(
    conversation_id: str,
    attachment_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Download the original preserved bytes (or inline text/artifact source) of a thread attachment."""
    found = archive_bridge.get_conversation(runtime, session.workspace_id, conversation_id)
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    att = work_package_store.get_attachment_for_download(session.workspace_id, conversation_id, attachment_id)
    if not att:
        raise HTTPException(status_code=404, detail="Attachment not found")
    safe_fn = Path(str(att.get("filename") or "attachment.bin")).name.replace('"', "")
    headers = {
        "Content-Disposition": f'attachment; filename="{safe_fn}"',
        "X-Content-Type-Options": "nosniff",
    }
    blob_path = att.get("blob_path")
    if blob_path and Path(str(blob_path)).is_file():
        return FileResponse(
            path=str(blob_path),
            media_type=str(att.get("mime_type") or "application/octet-stream"),
            headers=headers,
        )
    text_body = att.get("extracted_text")
    if text_body:
        mime = str(att.get("mime_type") or "text/plain")
        if not mime.startswith(("text/", "application/json", "application/xml", "image/svg")):
            mime = "text/plain"
        return Response(
            content=str(text_body).encode("utf-8"),
            media_type=f"{mime}; charset=utf-8",
            headers=headers,
        )
    raise HTTPException(
        status_code=404,
        detail="Attachment is reference-only (file bytes were not present in the export). Use Attach Missing Files to recover it.",
    )


@router.post("/conversations/{conversation_id}/attachments", status_code=201)
async def upload_conversation_attachment(
    conversation_id: str,
    file: UploadFile = File(...),
    attachment_id: str = Form(default=""),
    provider_file_id: str = Form(default=""),
    message_ordinal: int = Form(default=-1),
    direction: str = Form(default="uploaded"),
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Attach a file directly to a conversation or recover a `reference_only_missing` item."""
    found = archive_bridge.get_conversation(runtime, session.workspace_id, conversation_id)
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    chunks = []
    total = 0
    while True:
        chunk = await file.read(STREAM_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_ATTACHMENT_BYTES:
            raise HTTPException(status_code=413, detail="Attachment exceeds the 100 MB per-file limit")
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded attachment is empty")
    needed = work_package_store.quota_bytes_needed(
        session.workspace_id, raw_bytes, file.filename or "attachment.bin", file.content_type or ""
    )
    _enforce_hosted_storage_quota(session.workspace_id, needed)
    try:
        res = work_package_store.attach_file_to_conversation(
            session.workspace_id,
            conversation_id,
            filename=file.filename or "attachment.bin",
            content_bytes=raw_bytes,
            mime_type=file.content_type or "",
            direction=direction,
            message_ordinal=message_ordinal,
            provider_file_id=provider_file_id,
            attachment_id=attachment_id,
            source_origin="manual_attach",
            limit_bytes=HOSTED_STORAGE_BYTES,
        )
    except work_package_store.StorageQuotaExceededError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except work_package_store.StorageUsageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    cov = work_package_store.get_thread_attachments(session.workspace_id, conversation_id)["coverage"]
    runtime.event_bus.publish(session.workspace_id, "archive.updated", {"source": "attachment", "conversation_id": conversation_id})
    return {**res, "coverage": cov}


class ConfirmAttachmentMatchBody(BaseModel):
    target_attachment_id: str = Field(..., min_length=1, max_length=160)


@router.post("/conversations/{conversation_id}/attachments/{attachment_id}/confirm-match")
def confirm_conversation_attachment_match(
    conversation_id: str,
    attachment_id: str,
    body: ConfirmAttachmentMatchBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Explicitly confirm linking an uploaded attachment to a sizeless missing reference on the same thread."""
    found = archive_bridge.get_conversation(runtime, session.workspace_id, conversation_id)
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    try:
        res = work_package_store.confirm_proposed_attachment_match(
            session.workspace_id,
            conversation_id,
            attachment_id,
            body.target_attachment_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    cov = work_package_store.get_thread_attachments(session.workspace_id, conversation_id)["coverage"]
    runtime.event_bus.publish(session.workspace_id, "archive.updated", {"source": "attachment_confirm", "conversation_id": conversation_id})
    return {**res, "coverage": cov}


class BackfillAttachmentsBody(BaseModel):
    limit: int = Field(default=500, ge=1, le=2000)
    offset: int = Field(default=0, ge=0)


@router.post("/archive/attachments/backfill")
def backfill_archive_attachments(
    body: BackfillAttachmentsBody,
    session: SessionContext = Depends(require_editor),
):
    """Scan existing conversations' preserved raw_json to index attachments and Claude artifacts idempotently."""
    return work_package_store.backfill_workspace_attachments(
        session.workspace_id, limit=body.limit, offset=body.offset
    )


@router.get("/archive/correlate")
def correlate_archive_concept(
    topic: str = Query(..., min_length=2, max_length=120),
    max_threads: int = Query(default=20, ge=1, le=40),
    project_id: str | None = Query(default=None),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Trace how a concept, product, or architecture evolved across platforms with verbatim source citations."""
    allowed_ids: set[str] | None = None
    if project_id:
        from scia_api.routers.projects import get_project_store

        allowed_ids = get_project_store(runtime).list_conversation_ids(session.workspace_id, project_id)
    return archive_bridge.correlate_concept_across_archive(
        runtime,
        session.workspace_id,
        topic,
        allowed_ids=allowed_ids,
        max_threads=max_threads,
    )


class IntegrationAttachmentBody(BaseModel):
    conversation_id: str = Field(default="", max_length=160)
    conversation_source_id: str = Field(default="", max_length=240)
    platform: str = Field(default="", max_length=64)
    message_ordinal: int = Field(default=-1, ge=-1)
    message_source_id: str = Field(default="", max_length=160)
    provider_file_id: str = Field(default="", max_length=240)
    direction: str = Field(default="uploaded", max_length=32)
    kind: str = Field(default="", max_length=32)
    filename: str = Field(..., min_length=1, max_length=240)
    mime_type: str = Field(default="", max_length=160)
    content_base64: str = Field(..., min_length=1)
    source_origin: str = Field(default="clipper", max_length=64)


@router.post("/integrations/import-attachment", status_code=202)
def import_integration_attachment(
    body: IntegrationAttachmentBody,
    request: Request,
):
    """Receive an individual file captured by Seed Clipper or SeedBridge and link it to its thread/message."""
    import server as legacy_server

    auth_hdr = (request.headers.get("authorization") or "").strip()
    token = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    integration = legacy_server.authenticate_api_integration(token)
    if not integration:
        raise HTTPException(status_code=401, detail="Invalid or revoked connection token")

    ws_id = str(integration["workspace_id"])
    raw_cid = body.conversation_id.strip()
    cid = ""
    if raw_cid:
        cid = work_package_store.resolve_conversation_by_source_id(
            ws_id, raw_cid, body.platform or str(integration.get("provider") or "")
        ) or ""
    if not cid and body.conversation_source_id.strip():
        cid = work_package_store.resolve_conversation_by_source_id(
            ws_id, body.conversation_source_id.strip(), body.platform or str(integration.get("provider") or "")
        ) or ""
    if not cid:
        raise HTTPException(status_code=404, detail="Target conversation not found in this workspace; save the thread first.")

    try:
        raw_bytes = base64.b64decode(body.content_base64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid base64 content") from None
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Attachment bytes are empty")
    if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="Attachment exceeds the 100 MB per-file limit")

    needed = work_package_store.quota_bytes_needed(ws_id, raw_bytes, body.filename, body.mime_type)
    _enforce_hosted_storage_quota(ws_id, needed)

    try:
        res = work_package_store.attach_file_to_conversation(
            ws_id,
            cid,
            filename=body.filename,
            content_bytes=raw_bytes,
            mime_type=body.mime_type,
            direction=body.direction,
            kind=body.kind,
            message_ordinal=body.message_ordinal,
            message_source_id=body.message_source_id,
            provider_file_id=body.provider_file_id,
            conversation_source_id=body.conversation_source_id,
            source_origin=body.source_origin or "clipper",
            limit_bytes=HOSTED_STORAGE_BYTES,
        )
    except work_package_store.StorageQuotaExceededError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except work_package_store.StorageUsageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    legacy_server.record_api_delivery(integration["id"])
    cov = work_package_store.get_thread_attachments(ws_id, cid)["coverage"]
    return {
        "status": "attached",
        "conversation_id": cid,
        "attachment": res["attachment"],
        "duplicate": res["duplicate"],
        "recovered_missing": res["recovered_missing"],
        "coverage": cov,
    }
