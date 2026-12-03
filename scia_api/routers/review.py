"""Review Inbox, candidate analysis, immutable review ledger, and relationships."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2", tags=["review"])


class ReviewActionBody(BaseModel):
    action: str = Field(..., min_length=1, max_length=32)
    note: str = Field(default="", max_length=1000)


@router.get("/candidates")
def list_candidates(
    status: str = Query(default="pending"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    items = runtime.repo.list_candidates(session.workspace_id, status=status, limit=limit, offset=offset)
    total = runtime.repo.count_candidates(session.workspace_id, status=status)
    return {
        "candidates": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + len(items)) < total,
    }


@router.post("/candidates/analyze")
def analyze_archive(
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    return runtime.worker.run_two_pass_analysis(session.workspace_id)


@router.post("/candidates/{candidate_id}/review")
def review_candidate(
    candidate_id: str,
    body: ReviewActionBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    try:
        updated = runtime.repo.review_candidate(
            session.workspace_id,
            candidate_id,
            body.action,
            actor_id=session.user_id or "owner",
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not updated:
        raise HTTPException(status_code=404, detail="Candidate not found")
    runtime.event_bus.publish(
        session.workspace_id,
        "candidate.reviewed",
        {"candidate_id": candidate_id, "status": updated["status"], "action": body.action},
    )
    return {"candidate": updated}


@router.get("/candidates/{candidate_id}/history")
def candidate_history(
    candidate_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    return {"events": runtime.repo.review_history(session.workspace_id, candidate_id)}


@router.post("/relationships/generate")
def generate_relationships(
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    created = runtime.repo.generate_relationships(session.workspace_id)
    return {"created": created}
