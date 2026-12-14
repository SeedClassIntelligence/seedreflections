"""Persistent versioned work artifacts and Seed Signature verification state."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import seed_signature
from scia_api import archive_bridge
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2", tags=["artifacts"])

ALLOWED_ARTIFACT_KINDS = {"plan", "brief", "report", "task_set", "note", "code_bundle"}


class ArtifactCreateBody(BaseModel):
    kind: str | None = Field(default=None)
    type: str | None = Field(default=None)
    title: str = Field(..., min_length=1, max_length=200)
    content_md: str | None = Field(default=None, max_length=5_000_000)
    content: str | None = Field(default=None, max_length=5_000_000)
    status: str | None = Field(default="draft", max_length=40)
    project_id: str | None = None
    seed_id: str | None = None
    seed_ids: list[str] = Field(default_factory=list)
    conversation_ids: list[str] = Field(default_factory=list)
    evidence_manifest: list[dict[str, Any]] = Field(default_factory=list)


class ArtifactUpdateBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content_md: str | None = Field(default=None, max_length=5_000_000)
    content: str | None = Field(default=None, max_length=5_000_000)
    status: str | None = Field(default=None, max_length=40)
    project_id: str | None = Field(default=None, max_length=120)
    evidence_manifest: list[dict[str, Any]] | None = Field(default=None)


class ArtifactProjectBody(BaseModel):
    project_id: str | None = Field(default=None, max_length=120)


class ArtifactSignatureBody(BaseModel):
    signature_id: str = Field(..., min_length=1, max_length=200)
    certificate_url: str = Field(..., min_length=1, max_length=500)


def _resolve_kind(kind: str | None, legacy_type: str | None) -> str:
    val = (kind or legacy_type or "note").strip().lower()
    if val not in ALLOWED_ARTIFACT_KINDS:
        raise HTTPException(status_code=422, detail=f"Unsupported artifact kind: {val}")
    return val


def _resolve_content(content_md: str | None, content: str | None) -> str:
    text = content_md if content_md is not None else content
    if text is None or not str(text).strip():
        raise HTTPException(status_code=422, detail="Artifact content is required")
    return str(text)


@router.get("/artifacts")
def list_artifacts(
    type: str = Query(default="", max_length=40),  # noqa: A002
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    items = archive_bridge.list_artifacts(runtime, session.workspace_id, artifact_type=type.strip())
    return {"artifacts": items, "total": len(items)}


@router.post("/artifacts", status_code=201)
def create_artifact(
    body: ArtifactCreateBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    kind = _resolve_kind(body.kind, body.type)
    content = _resolve_content(body.content_md, body.content)
    seed_id = body.seed_id or (body.seed_ids[0] if body.seed_ids else None)
    artifact = runtime.repo.save_artifact(
        session.workspace_id,
        kind=kind,
        title=body.title,
        content_md=content,
        created_by="user",
        project_id=body.project_id,
        seed_id=seed_id,
        evidence_manifest=body.evidence_manifest,
    )
    norm = archive_bridge.normalize_artifact(
        {**artifact, "status": body.status or "draft", "seed_ids": body.seed_ids, "conversation_ids": body.conversation_ids}
    )
    archive_bridge.sync_artifact_to_legacy(runtime, session.workspace_id, norm)
    return {"artifact": norm}


@router.get("/artifacts/{artifact_id}")
def get_artifact(
    artifact_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    artifact = archive_bridge.get_artifact(runtime, session.workspace_id, artifact_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return {"artifact": artifact}


@router.get("/artifacts/{artifact_id}/export")
def export_artifact(
    artifact_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    artifact = archive_bridge.get_artifact(runtime, session.workspace_id, artifact_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="Artifact not found")
    markdown = (
        f"# {artifact.get('title', 'Untitled artifact')}\n\n"
        f"Type: {artifact.get('type', 'note')}  \n"
        f"Status: {artifact.get('status', 'draft')}\n\n"
        f"{artifact.get('content_md', '')}\n"
    )
    return {"artifact": artifact, "markdown": markdown}


def _update_artifact_impl(
    artifact_id: str,
    body: ArtifactUpdateBody,
    session: SessionContext,
    runtime: AppRuntime,
):
    existing = archive_bridge.get_artifact(runtime, session.workspace_id, artifact_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Artifact not found")
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="Artifact title cannot be empty")
    else:
        title = str(existing.get("title") or "Untitled artifact").strip()
    if body.content_md is not None or body.content is not None:
        content = _resolve_content(body.content_md, body.content)
    else:
        content = str(existing.get("content_md") or existing.get("content") or "")
        if not content.strip():
            raise HTTPException(status_code=422, detail="Artifact content is required")
    manifest = body.evidence_manifest if body.evidence_manifest is not None else (existing.get("evidence_manifest") or [])
    kind = str(existing.get("kind") or existing.get("type") or "note")
    try:
        artifact = runtime.repo.save_artifact(
            session.workspace_id,
            kind=kind,
            title=title,
            content_md=content,
            evidence_manifest=manifest,
            artifact_id=artifact_id,
        )
    except KeyError:
        # Artifact only exists in legacy workspace_store: promote it cleanly
        artifact = runtime.repo.save_artifact(
            session.workspace_id,
            kind=kind,
            title=title,
            content_md=content,
            evidence_manifest=manifest,
        )
    norm = archive_bridge.normalize_artifact({**artifact, "status": body.status or artifact.get("status", "draft")})
    archive_bridge.sync_artifact_to_legacy(runtime, session.workspace_id, norm)
    return {"artifact": norm}


@router.put("/artifacts/{artifact_id}")
def update_artifact(
    artifact_id: str,
    body: ArtifactUpdateBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    return _update_artifact_impl(artifact_id, body, session, runtime)


@router.post("/artifacts/{artifact_id}")
def update_artifact_post(
    artifact_id: str,
    body: ArtifactUpdateBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Legacy consumer-dashboard compatibility alias for artifact updates."""
    return _update_artifact_impl(artifact_id, body, session, runtime)


@router.patch("/artifacts/{artifact_id}/project")
def assign_artifact_project(
    artifact_id: str,
    body: ArtifactProjectBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Assign (or unassign) a saved artifact to a workspace Project."""
    proj_name = None
    if body.project_id:
        from scia_api.routers.projects import find_project_meta

        meta = find_project_meta(session.workspace_id, body.project_id)
        if meta:
            proj_name = meta.get("name")
    updated = runtime.repo.assign_artifact_project(
        session.workspace_id,
        artifact_id,
        body.project_id,
        project_name=proj_name,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Artifact not found")
    norm = archive_bridge.normalize_artifact(updated)
    archive_bridge.sync_artifact_to_legacy(runtime, session.workspace_id, norm)
    return {"artifact": norm}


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
    norm = archive_bridge.normalize_artifact(updated)
    archive_bridge.sync_artifact_to_legacy(runtime, session.workspace_id, norm)
    return {"artifact": norm}


@router.post("/artifacts/{artifact_id}/signature/bridge")
def sign_artifact_via_bridge(
    artifact_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Cryptographically bind the exact server-stored artifact SHA-256 via Seed Signature bridge."""
    artifact = archive_bridge.get_artifact(runtime, session.workspace_id, artifact_id)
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
    norm = archive_bridge.normalize_artifact(updated or artifact)
    archive_bridge.sync_artifact_to_legacy(runtime, session.workspace_id, norm)
    return {"artifact": norm, "signature": signed}
