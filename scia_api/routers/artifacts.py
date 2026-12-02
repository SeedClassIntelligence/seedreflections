"""Persistent versioned work artifacts and Seed Signature verification state."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import seed_signature
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2", tags=["artifacts"])


class ArtifactCreateBody(BaseModel):
    kind: str = Field(default="note", pattern="^(plan|brief|report|task_set|note|code_bundle)$")
    title: str = Field(..., min_length=1, max_length=200)
    content_md: str = Field(..., min_length=1, max_length=200000)
    project_id: str | None = None
    seed_id: str | None = None
    evidence_manifest: list[dict[str, Any]] = Field(default_factory=list)


class ArtifactUpdateBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content_md: str = Field(..., min_length=1, max_length=200000)
    evidence_manifest: list[dict[str, Any]] = Field(default_factory=list)


class ArtifactSignatureBody(BaseModel):
    signature_id: str = Field(..., min_length=1, max_length=200)
    certificate_url: str = Field(..., min_length=1, max_length=500)


@router.post("/artifacts", status_code=201)
def create_artifact(
    body: ArtifactCreateBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    artifact = runtime.repo.save_artifact(
        session.workspace_id,
        kind=body.kind,
        title=body.title,
        content_md=body.content_md,
        created_by="user",
        project_id=body.project_id,
        seed_id=body.seed_id,
        evidence_manifest=body.evidence_manifest,
    )
    return {"artifact": artifact}


@router.get("/artifacts/{artifact_id}")
def get_artifact(
    artifact_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    artifact = runtime.repo.get_artifact(session.workspace_id, artifact_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return {"artifact": artifact}


@router.put("/artifacts/{artifact_id}")
def update_artifact(
    artifact_id: str,
    body: ArtifactUpdateBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    try:
        artifact = runtime.repo.save_artifact(
            session.workspace_id,
            kind="note",
            title=body.title,
            content_md=body.content_md,
            evidence_manifest=body.evidence_manifest,
            artifact_id=artifact_id,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="Artifact not found") from None
    return {"artifact": artifact}


@router.post("/artifacts/{artifact_id}/signature")
def attach_signature(
    artifact_id: str,
    body: ArtifactSignatureBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    updated = runtime.repo.record_artifact_signature(
        session.workspace_id, artifact_id, body.signature_id, body.certificate_url
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return {"artifact": updated}


@router.post("/artifacts/{artifact_id}/signature/bridge")
def sign_artifact_via_bridge(
    artifact_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Cryptographically bind the exact server-stored artifact SHA-256 via Seed Signature bridge."""
    artifact = runtime.repo.get_artifact(session.workspace_id, artifact_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="Artifact not found")
    try:
        signed = seed_signature.sign_digest_bridge(
            session.user_id or "owner",
            artifact["content_sha256"],
            title=artifact["title"],
            evidence_manifest=artifact.get("evidence_manifest"),
        )
    except seed_signature.SignatureError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    updated = runtime.repo.record_artifact_signature(
        session.workspace_id,
        artifact_id,
        signed["signature_id"],
        signed["certificate_url"],
    )
    return {"artifact": updated, "signature": signed}
