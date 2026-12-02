"""Archive conversations, full-text search, async imports, sources, and overview."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response

from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2", tags=["archive"])


@router.get("/conversations")
def list_conversations(
    q: str = Query(default="", max_length=300),
    limit: int = Query(default=250, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    items = runtime.repo.list_conversations(session.workspace_id, query=q, limit=limit, offset=offset)
    total = runtime.repo.count_conversations(session.workspace_id, query=q)
    return {
        "conversations": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + len(items)) < total,
    }


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    found = runtime.repo.get_conversation(session.workspace_id, conversation_id)
    if not found:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return found


@router.get("/overview")
def overview(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    coverage = runtime.repo.source_coverage(session.workspace_id)
    total_conversations = sum(int(row["conversations"]) for row in coverage)
    total_messages = sum(int(row["messages"]) for row in coverage)
    total_unreadable = sum(int(row["unreadable"]) for row in coverage)
    pending_candidates = runtime.repo.count_candidates(session.workspace_id, "pending")
    accepted_candidates = runtime.repo.count_candidates(session.workspace_id, "accepted")
    return {
        "workspace_id": session.workspace_id,
        "conversations": total_conversations,
        "messages": total_messages,
        "unreadable_conversations": total_unreadable,
        "pending_candidates": pending_candidates,
        "accepted_candidates": accepted_candidates,
        "source_coverage": coverage,
    }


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
    return {"jobs": runtime.worker.list_import_jobs(session.workspace_id, limit=limit)}


@router.get("/imports/jobs/{job_id}")
def get_import_job(
    job_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    job = runtime.worker.get_import_job(session.workspace_id, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Import job not found")
    return job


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
