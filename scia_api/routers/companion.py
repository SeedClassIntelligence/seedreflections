"""Pluggable companion job routes backed by companion_jobs + runner_registry."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import companion_jobs
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2/companion", tags=["companion"])


class CreateCompanionJobBody(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=200)
    conversation_id: str = Field(..., min_length=1, max_length=200)
    prompt: str = Field(..., min_length=1, max_length=20000)
    seed_id: str | None = Field(default=None, max_length=200)
    runner: str = Field(default="opencode", max_length=60)
    capability_scope: str = Field(default="archive_read_draft", max_length=60)


def _ensure_companion_enabled(runtime: AppRuntime) -> None:
    if not runtime.companion_enabled:
        raise HTTPException(status_code=404, detail="Companion API is disabled on this deployment")


@router.post("/jobs", status_code=201)
def create_job(
    body: CreateCompanionJobBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    if not runtime.repo.get_conversation(session.workspace_id, body.conversation_id):
        raise HTTPException(status_code=404, detail="Selected conversation not found in workspace")
    try:
        job = companion_jobs.create(
            session.workspace_id,
            session.user_id or "owner",
            body.device_id,
            body.conversation_id,
            body.prompt,
            seed_id=body.seed_id,
            runner=body.runner,
            capability_scope=body.capability_scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    runtime.event_bus.publish(
        session.workspace_id,
        "companion.job_queued",
        {"job_id": job["id"], "runner": job["runner"], "capability_scope": job["capability_scope"]},
    )
    return {"job": job}


@router.get("/jobs")
def list_jobs(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    return {"jobs": companion_jobs.list_jobs(session.workspace_id)}


@router.get("/jobs/{job_id}")
def get_job(
    job_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    job = companion_jobs.get(session.workspace_id, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Companion job not found")
    return {"job": job, "events": companion_jobs.events(session.workspace_id, job_id) or []}
