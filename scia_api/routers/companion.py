"""Full companion device pairing, pluggable job lifecycle, permission cards, and draft verification."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import agent_tokens
import companion_jobs
import companion_pairing
import companion_result
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2/companion", tags=["companion"])


class CancelPairBody(BaseModel):
    id: str = Field(..., min_length=1, max_length=120)


class ClaimPairBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=80)


class RevokeDeviceBody(BaseModel):
    id: str = Field(..., min_length=1, max_length=120)


class CreateCompanionJobBody(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=200)
    conversation_id: str = Field(..., min_length=1, max_length=200)
    prompt: str = Field(..., min_length=1, max_length=20000)
    seed_id: str | None = Field(default=None, max_length=200)
    runner: str = Field(default="opencode", max_length=60)
    capability_scope: str = Field(default="archive_read_draft", max_length=60)
    profile_id: str = Field(default="archive_analyst", max_length=60)


class PermissionRequestBody(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=120)
    tool: str = Field(..., min_length=1, max_length=120)
    target: str = Field(default="", max_length=300)
    summary: str = Field(..., min_length=1, max_length=600)
    expected_generation: int | None = None


class PermissionDecisionBody(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=120)
    behavior: str = Field(..., pattern="^(allow|deny)$")
    expected_generation: int


class CompleteJobBody(BaseModel):
    draft_text: str = Field(..., min_length=1, max_length=20000)
    source_message: int = Field(..., ge=0)
    quote: str = Field(..., min_length=12, max_length=1200)
    title: str = Field(default="", max_length=200)


class FailJobBody(BaseModel):
    error: str = Field(..., min_length=1, max_length=200)


def _ensure_companion_enabled(runtime: AppRuntime) -> None:
    if not runtime.companion_enabled:
        raise HTTPException(status_code=404, detail="Companion API is disabled on this deployment")


def _require_device(request: Request) -> dict[str, Any]:
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    device = companion_pairing.verify(token)
    if not device:
        raise HTTPException(status_code=401, detail="Valid paired device token required")
    return device


def _revoke_job_grant(workspace_id: str, job: dict[str, Any] | None) -> None:
    if job and job.get("grant_id"):
        agent_tokens.revoke_token(workspace_id, job["grant_id"])


# ---- Signed-in User Routes ---------------------------------------------------

@router.post("/pair/request", status_code=201)
def request_pairing(
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    try:
        return companion_pairing.create_request(session.workspace_id, session.user_id or "owner")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/pair/cancel")
def cancel_pairing(
    body: CancelPairBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ok = companion_pairing.cancel_request(session.workspace_id, session.user_id or "owner", body.id)
    if not ok:
        raise HTTPException(status_code=404, detail="Pairing request not found")
    return {"cancelled": True}


@router.get("/devices")
def list_devices(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    return {"devices": companion_pairing.list_devices(session.workspace_id, session.user_id or "owner")}


@router.post("/devices/revoke")
def revoke_device(
    body: RevokeDeviceBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    owner_id = session.user_id or "owner"
    if not companion_pairing.revoke(session.workspace_id, owner_id, body.id):
        raise HTTPException(status_code=404, detail="Device not found")
    for active in companion_jobs.active_for_device(session.workspace_id, owner_id, body.id):
        _revoke_job_grant(session.workspace_id, active)
        companion_jobs.transition(
            session.workspace_id, active["id"], active["state"], "cancelled",
            "device_revoked", {"device_id": body.id},
        )
    return {"revoked": True}


@router.post("/jobs", status_code=201)
def create_job(
    body: CreateCompanionJobBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    owner_id = session.user_id or "owner"
    if not companion_pairing.active_device(session.workspace_id, owner_id, body.device_id):
        raise HTTPException(status_code=404, detail="Paired device is unavailable or revoked")
    if not runtime.repo.get_conversation(session.workspace_id, body.conversation_id):
        raise HTTPException(status_code=404, detail="Selected conversation not found in workspace")
    try:
        job = companion_jobs.create(
            session.workspace_id,
            owner_id,
            body.device_id,
            body.conversation_id,
            body.prompt,
            seed_id=body.seed_id,
            runner=body.runner,
            capability_scope=body.capability_scope,
            profile_id=body.profile_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    runtime.event_bus.publish(
        session.workspace_id,
        "companion.job_queued",
        {
            "job_id": job["id"],
            "runner": job["runner"],
            "capability_scope": job["capability_scope"],
            "profile_id": job["profile_id"],
        },
    )
    return {"job": job}


@router.get("/jobs")
def list_jobs(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    return {"jobs": companion_jobs.list_jobs(session.workspace_id, owner_id=session.user_id or "owner")}


@router.get("/jobs/{job_id}")
def get_job(
    job_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    job = companion_jobs.get(session.workspace_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")
    return {"job": job, "events": companion_jobs.events(session.workspace_id, job_id) or []}


@router.post("/jobs/{job_id}/permission")
def decide_permission(
    job_id: str,
    body: PermissionDecisionBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ws_id = session.workspace_id
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")
    latest = companion_jobs.latest_event(ws_id, job_id)
    if not latest or latest["kind"] != "permission_request" or latest["payload"].get("request_id") != body.request_id:
        raise HTTPException(status_code=409, detail="Permission card is stale or no longer pending")

    next_state = "running" if body.behavior == "allow" else "cancelled"
    updated = companion_jobs.transition(
        ws_id, job_id, "needs_input", next_state,
        "permission_decision",
        {"request_id": body.request_id, "behavior": body.behavior},
        expected_generation=body.expected_generation,
    )
    if not updated:
        raise HTTPException(status_code=409, detail="Permission card generation mismatch")
    if body.behavior == "deny":
        _revoke_job_grant(ws_id, updated)
    runtime.event_bus.publish(
        ws_id,
        "companion.permission_decided",
        {"job_id": job_id, "request_id": body.request_id, "behavior": body.behavior, "state": updated["state"]},
    )
    return {"job": updated}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    job_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ws_id = session.workspace_id
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")
    if job["state"] not in {"queued", "running", "needs_input"}:
        raise HTTPException(status_code=409, detail=f"Cannot cancel job in state '{job['state']}'")
    _revoke_job_grant(ws_id, job)
    updated = companion_jobs.transition(ws_id, job_id, job["state"], "cancelled", "cancelled", {})
    if not updated:
        raise HTTPException(status_code=409, detail="Job state changed concurrently")
    runtime.event_bus.publish(ws_id, "companion.job_cancelled", {"job_id": job_id})
    return {"job": updated}


@router.post("/jobs/{job_id}/save-draft", status_code=201)
def save_job_draft(
    job_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ws_id = session.workspace_id
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")
    if job["state"] != "completed" or not job.get("draft_text"):
        raise HTTPException(status_code=409, detail="Job does not have a completed verified draft")
    if job.get("artifact_id"):
        existing = runtime.repo.get_artifact(ws_id, job["artifact_id"])
        if existing:
            return {"artifact": existing, "job": job}

    conv = runtime.repo.get_conversation(ws_id, job["conversation_id"])
    conv_title = (conv or {}).get("conversation", {}).get("title") or "Source conversation"
    artifact = runtime.repo.save_artifact(
        ws_id,
        kind="plan",
        title=f"Companion draft — {conv_title}",
        content_md=job["draft_text"],
        created_by="assistant",
        seed_id=job.get("seed_id"),
        evidence_manifest=[{
            "conversation_id": job["conversation_id"],
            "title": conv_title,
            "messages": [job["source_message"]] if job.get("source_message") is not None else [],
            "runner": job["runner"],
            "job_id": job["id"],
        }],
    )
    linked = companion_jobs.link_artifact(ws_id, job_id, artifact["id"])
    return {"artifact": artifact, "job": linked or job}


# ---- Paired Companion Device Routes (srdevice_* Bearer Auth) -----------------

@router.post("/pair/claim", status_code=201)
def claim_pairing(
    body: ClaimPairBody,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    claimed = companion_pairing.claim(body.code, body.name)
    if not claimed:
        raise HTTPException(status_code=400, detail="Pairing code is invalid, expired, or already claimed")
    return claimed


@router.get("/device/next")
def device_next_job(
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    job = companion_jobs.next_queued(device["workspace_id"], device["owner_id"], device["id"])
    return {"job": job}


@router.get("/device/jobs/{job_id}")
def device_get_job(
    job_id: str,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    job = companion_jobs.get(device["workspace_id"], job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    return {"job": job, "events": companion_jobs.events(device["workspace_id"], job_id) or []}


@router.post("/device/jobs/{job_id}/claim")
def device_claim_job(
    job_id: str,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    if job["state"] != "queued":
        raise HTTPException(status_code=409, detail="Job is no longer queued")

    grant = agent_tokens.create_token(
        ws_id, f"companion:{job['runner']}:{job_id[:8]}", minutes=15, companion_job_id=job_id
    )
    try:
        updated = companion_jobs.transition(
            ws_id, job_id, "queued", "running", "claimed",
            {"device_id": device["id"], "runner": job["runner"]},
            grant_id=grant["id"], grant_expires_at=grant["expires_at"], expected_generation=0,
        )
    except Exception:
        agent_tokens.revoke_token(ws_id, grant["id"])
        raise
    if not updated:
        agent_tokens.revoke_token(ws_id, grant["id"])
        raise HTTPException(status_code=409, detail="Job was already claimed")
    runtime.event_bus.publish(ws_id, "companion.job_running", {"job_id": job_id, "runner": job["runner"]})
    return {"job": updated, "source_grant_token": grant["token"], "grant_expires_at": grant["expires_at"]}


@router.post("/device/jobs/{job_id}/permission-request")
def device_request_permission(
    job_id: str,
    body: PermissionRequestBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    payload = {"request_id": body.request_id, "tool": body.tool, "target": body.target, "summary": body.summary}
    updated = companion_jobs.transition(
        ws_id, job_id, "running", "needs_input", "permission_request", payload,
        expected_generation=body.expected_generation,
    )
    if not updated:
        raise HTTPException(status_code=409, detail="Job is not in a claimable running state")
    runtime.event_bus.publish(
        ws_id,
        "companion.permission_requested",
        {"job_id": job_id, "generation": updated["generation"], **payload},
    )
    return {"job": updated}


@router.post("/device/jobs/{job_id}/complete")
def device_complete_job(
    job_id: str,
    body: CompleteJobBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    if job["state"] != "running":
        _revoke_job_grant(ws_id, job)
        raise HTTPException(status_code=409, detail="Job is not running")

    try:
        if not companion_jobs.was_read(ws_id, job_id, body.source_message):
            raise ValueError("Quoted source message was never read through SeedReflections MCP")
        conv = runtime.repo.get_conversation(ws_id, job["conversation_id"])
        verified = companion_result.verify(conv, body.source_message, body.quote, body.draft_text)
    except ValueError as exc:
        _revoke_job_grant(ws_id, job)
        companion_jobs.transition(ws_id, job_id, "running", "failed", "verification_failed", {"error": str(exc)}, error=str(exc)[:200])
        raise HTTPException(status_code=400, detail=str(exc)) from None

    _revoke_job_grant(ws_id, job)
    updated = companion_jobs.transition(
        ws_id, job_id, "running", "completed", "completed",
        {"verified": verified},
        draft_text=body.draft_text,
        source_message=body.source_message,
    )
    if not updated:
        raise HTTPException(status_code=409, detail="Job state changed concurrently")
    runtime.event_bus.publish(ws_id, "companion.job_completed", {"job_id": job_id, "verified": verified})
    return {"job": updated, "verified": verified}


@router.post("/device/jobs/{job_id}/fail")
def device_fail_job(
    job_id: str,
    body: FailJobBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    _revoke_job_grant(ws_id, job)
    if job["state"] in {"running", "needs_input"}:
        updated = companion_jobs.transition(ws_id, job_id, job["state"], "failed", "failed", {"error": body.error}, error=body.error)
        runtime.event_bus.publish(ws_id, "companion.job_failed", {"job_id": job_id, "error": body.error})
        return {"job": updated}
    return {"job": job}
