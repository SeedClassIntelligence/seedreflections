"""Archive conversations, full-text search, async imports, sources, and overview."""
from __future__ import annotations

import os
import tempfile
import threading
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
