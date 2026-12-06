"""Archive conversations, full-text search, async imports, sources, and overview."""
from __future__ import annotations

from collections import Counter
import io
import os
import re
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response, StreamingResponse

import archive_store
import tenant_archive_store
from scia_api import archive_bridge, readable_export
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2", tags=["archive"])

MAX_UPLOAD_BYTES = int(os.environ.get("SEED_REFLECTIONS_MAX_UPLOAD_BYTES", str(2 * 1024 * 1024 * 1024)))
HOSTED_STORAGE_BYTES = int(os.environ.get("SEED_REFLECTIONS_HOSTED_STORAGE_BYTES", str(5 * 1024 * 1024 * 1024)))
STREAM_CHUNK_BYTES = 256 * 1024


def _normalize_legacy_job(job: dict[str, Any]) -> dict[str, Any]:
    out = dict(job)
    out.setdefault("job_id", out.get("id"))
    return out


@router.get("/conversations")
def list_conversations(
    q: str = Query(default="", max_length=300),
    limit: int = Query(default=250, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    items, total = archive_bridge.list_conversations(
        runtime, session.workspace_id, query=q, limit=limit, offset=offset
    )
    return {
        "conversations": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + len(items)) < total,
    }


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
    }


@router.get("/overview")
def overview(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    return archive_bridge.merged_overview(runtime, session.workspace_id)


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
        try:
            used = int((tenant_archive_store.usage(ws_id) or {}).get("source_bytes") or 0)
        except Exception:
            used = 0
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
        fd, raw_path = tempfile.mkstemp(prefix="sr_upload_", suffix=suffix)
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
        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise

    import server as legacy_server

    staged_str = str(tmp_path)
    if ws_id == "local":
        job_id = archive_store.create_import_job(filename)

        def _run_local() -> None:
            legacy_server.process_import_job(job_id, filename, staged_str)
            runtime.event_bus.publish(ws_id, "archive.updated", {"source": "upload", "job_id": job_id, "filename": filename})

        threading.Thread(target=_run_local, daemon=True).start()
    else:
        job = tenant_archive_store.create_import_job(ws_id, filename)
        job_id = job["id"]

        def _run_tenant() -> None:
            legacy_server.process_tenant_import_job(ws_id, job_id, filename, staged_str)
            runtime.event_bus.publish(ws_id, "archive.updated", {"source": "upload", "job_id": job_id, "filename": filename})

        threading.Thread(target=_run_tenant, daemon=True).start()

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
            zf.write(path, arcname=f"seedreflections-browser-clipper/{rel}")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="seedreflections-browser-clipper.zip"',
            "Cache-Control": "no-cache",
        },
    )


@router.get("/seedbridge/download")
def download_seedbridge_auto_scanner():
    """Package the standalone pure-Python SeedBridge v2.0 Auto-Scanner (zero pip install required)."""
    client_path = _REPO_ROOT / "seedbridge_client.py"
    formats_path = _REPO_ROOT / "cli" / "cli_anything" / "seedreflections" / "core" / "source_formats.py"
    if not client_path.is_file() or not formats_path.is_file():
        raise HTTPException(status_code=404, detail="SeedBridge package files not found")

    run_bat = (
        "@echo off\r\n"
        "cd /d \"%~dp0\"\r\n"
        "echo Starting SeedBridge v2.0 Auto-Scanner...\r\n"
        "where python >nul 2>nul\r\n"
        "if %errorlevel%==0 (\r\n"
        "  python seedbridge_client.py auto --server https://seedreflections.com\r\n"
        ") else (\r\n"
        "  py -3 seedbridge_client.py auto --server https://seedreflections.com\r\n"
        ")\r\n"
        "pause\r\n"
    )
    run_sh = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "cd \"$(dirname \"$0\")\"\n"
        "python3 seedbridge_client.py auto --server https://seedreflections.com\n"
    )
    readme = (
        "SeedBridge v2.0 — Automatic Local AI Conversation Discovery & Sync\n"
        "==================================================================\n\n"
        "1. Unzip this folder anywhere on your computer.\n"
        "2. Windows: double-click Run-SeedBridge.bat\n"
        "   macOS / Linux: run  bash run-seedbridge.sh\n"
        "3. Paste your SeedBridge token (from SeedReflections -> Sources & SeedBridge).\n"
        "4. SeedBridge scans ONLY known local AI conversation folders (Antigravity, Codex,\n"
        "   Claude Code, Gemini CLI, OpenCode, Cursor, Jan, and AI exports in Downloads),\n"
        "   shows exact counts per platform, and lets you pick specific platforms or Load All.\n"
        "5. Choose Watch Mode to keep new and updated conversations syncing automatically.\n\n"
        "Zero pip install required (pure Python 3 standard library). Read-only — never alters your files.\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(client_path, arcname="seedreflections-seedbridge/seedbridge_client.py")
        zf.write(formats_path, arcname="seedreflections-seedbridge/source_formats.py")
        zf.writestr("seedreflections-seedbridge/Run-SeedBridge.bat", run_bat)
        sh_info = zipfile.ZipInfo("seedreflections-seedbridge/run-seedbridge.sh")
        sh_info.external_attr = 0o755 << 16
        zf.writestr(sh_info, run_sh)
        zf.writestr("seedreflections-seedbridge/README.txt", readme)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="seedreflections-seedbridge.zip"',
            "Cache-Control": "no-cache",
        },
    )
