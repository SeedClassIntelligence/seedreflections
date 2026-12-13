"""Bounded SRT1 Canonical V1.0 Continuity API routes (`/api/v2/srt1/*`).

Exposes the 7 canonical SRT1 operations (`observe`, `state`, `context`, `reclaim`,
`checkpoint`, `verify`, `clarifications`) scoped strictly to the authenticated
workspace (and optional isolated project or workspace session).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2/srt1", tags=["srt1"])


class ObserveBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=24000)
    source_type: str = Field(default="USER_INPUT", max_length=40)
    session_id: str | None = Field(default=None, max_length=120)
    project_id: str | None = Field(default=None, max_length=120)
    external_source_id: str | None = Field(default=None, max_length=160)


class ContextBody(BaseModel):
    task: str = Field(..., min_length=1, max_length=6000)
    session_id: str | None = Field(default=None, max_length=120)
    project_id: str | None = Field(default=None, max_length=120)
    budget: int | None = Field(default=1800, ge=200, le=16000)
    exact_wording: bool = False


class ReclaimBody(BaseModel):
    target: str = Field(..., min_length=1, max_length=120)
    session_id: str | None = Field(default=None, max_length=120)
    project_id: str | None = Field(default=None, max_length=120)


class CheckpointBody(BaseModel):
    reason: str = Field(default="user_checkpoint", max_length=240)
    session_id: str | None = Field(default=None, max_length=120)
    project_id: str | None = Field(default=None, max_length=120)


class VerifyBody(BaseModel):
    item_id: str | None = Field(default=None, max_length=120)
    session_id: str | None = Field(default=None, max_length=120)
    project_id: str | None = Field(default=None, max_length=120)


class ClarificationDecisionBody(BaseModel):
    accept: bool
    note: str = Field(default="", max_length=1000)


def _require_srt1(runtime: AppRuntime):
    mgr = getattr(runtime, "srt1", None)
    if mgr is None:
        raise HTTPException(status_code=503, detail="SRT1 continuity engine is not initialized")
    return mgr


@router.get("/state")
def get_srt1_state(
    session_id: str | None = Query(default=None, max_length=120),
    project_id: str | None = Query(default=None, max_length=120),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    mgr = _require_srt1(runtime)
    ws_id = session.workspace_id or "local"
    stream_id = mgr.ensure_stream(ws_id, project_id=project_id, session_id=session_id)
    return mgr.get_full_inspection(ws_id, stream_id=stream_id)


@router.post("/observe")
def observe_srt1(
    body: ObserveBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    mgr = _require_srt1(runtime)
    ws_id = session.workspace_id or "local"
    stream_id = mgr.ensure_stream(ws_id, project_id=body.project_id, session_id=body.session_id)
    result = mgr.observe(
        ws_id,
        stream_id=stream_id,
        content=body.content,
        source_type=body.source_type,
        external_source_id=body.external_source_id,
    )
    inspection = mgr.get_full_inspection(ws_id, stream_id=stream_id)
    return {"result": result, "summary": inspection["summary"], "state": inspection["state"]}


@router.post("/context")
def get_srt1_context(
    body: ContextBody,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    mgr = _require_srt1(runtime)
    ws_id = session.workspace_id or "local"
    stream_id = mgr.ensure_stream(ws_id, project_id=body.project_id, session_id=body.session_id)
    return mgr.get_context_package(
        ws_id,
        stream_id=stream_id,
        task=body.task,
        budget=body.budget,
        exact_wording=body.exact_wording,
    )


@router.post("/reclaim")
def reclaim_srt1(
    body: ReclaimBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    mgr = _require_srt1(runtime)
    ws_id = session.workspace_id or "local"
    stream_id = mgr.ensure_stream(ws_id, project_id=body.project_id, session_id=body.session_id)
    try:
        reclaimed = mgr.reclaim_target(ws_id, stream_id=stream_id, target=body.target)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    inspection = mgr.get_full_inspection(ws_id, stream_id=stream_id)
    return {"reclaimed": reclaimed, "summary": inspection["summary"], "state": inspection["state"]}


@router.post("/checkpoint")
def checkpoint_srt1(
    body: CheckpointBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    mgr = _require_srt1(runtime)
    ws_id = session.workspace_id or "local"
    stream_id = mgr.ensure_stream(ws_id, project_id=body.project_id, session_id=body.session_id)
    return mgr.checkpoint(ws_id, stream_id=stream_id, reason=body.reason)


@router.post("/verify")
def verify_srt1(
    body: VerifyBody,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    mgr = _require_srt1(runtime)
    ws_id = session.workspace_id or "local"
    stream_id = mgr.ensure_stream(ws_id, project_id=body.project_id, session_id=body.session_id)
    try:
        return mgr.verify(ws_id, stream_id=stream_id, item_id=body.item_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/clarifications/{clarification_id}")
def resolve_srt1_clarification(
    clarification_id: str,
    body: ClarificationDecisionBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    mgr = _require_srt1(runtime)
    ws_id = session.workspace_id or "local"
    try:
        return mgr.answer_clarification(
            ws_id,
            clarification_id=clarification_id,
            accept=body.accept,
            note=body.note,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
