"""Cross-AI Idea Continuity routes: discover clusters, compare perspectives, and confirm continuing Seeds."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from model_invoke import ModelCallError
from scia_api import archive_bridge
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_api.idea_continuity import compare_conversations, discover_continuity_clusters
from scia_api.model_gateway_v2 import ModelRoute

router = APIRouter(prefix="/api/v2/continuity", tags=["continuity"])


class ContinuityCompareBody(BaseModel):
    conversation_ids: list[str] = Field(..., min_length=2, max_length=8)
    topic: str = Field(default="", max_length=200)
    synthesize: bool = False
    provider: str = Field(default="ollama", max_length=40)
    model: str = Field(default="qwen2.5:7b", max_length=120)
    billed: str = Field(default="platform", pattern="^(platform|own_key)$")


class ContinuityConfirmBody(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    conversation_ids: list[str] = Field(..., min_length=2, max_length=8)
    content_md: str = Field(default="", max_length=60000)
    kind: str = Field(default="brief", pattern="^(plan|brief|report|task_set|note)$")
    project_id: str | None = None
    seed_id: str | None = None


@router.get("/clusters")
def list_continuity_clusters(
    q: str = Query(default="", max_length=200),
    cross_platform_only: bool = Query(default=False),
    min_score: float = Query(default=0.14, ge=0.05, le=0.95),
    limit: int = Query(default=15, ge=1, le=40),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Discover correlated conversation clusters across platforms and timeout handoffs."""
    return discover_continuity_clusters(
        runtime,
        session.workspace_id,
        query=q,
        cross_platform_only=cross_platform_only,
        min_score=min_score,
        limit=limit,
    )


@router.post("/compare")
def compare_continuity_cluster(
    body: ContinuityCompareBody,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Compare how different AIs understood the same evolving idea, with verbatim citations."""
    route: ModelRoute | None = None
    if body.synthesize:
        provider = body.provider.strip().lower()
        api_key = ""
        if provider != "ollama":
            if body.billed == "own_key":
                api_key = runtime.gateway.resolve_workspace_key(session.workspace_id, provider)
            else:
                api_key = runtime.gateway.resolve_platform_key(provider)
            if not api_key:
                raise HTTPException(
                    status_code=400,
                    detail=f"No {'own-account' if body.billed == 'own_key' else 'SeedReflections AI'} key configured for {provider}.",
                )
        route = ModelRoute(provider=provider, model=body.model, api_key=api_key, billed=body.billed)

    try:
        return compare_conversations(
            runtime,
            session.workspace_id,
            body.conversation_ids,
            topic=body.topic,
            synthesize=body.synthesize,
            route=route,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.post("/confirm", status_code=201)
def confirm_continuing_seed(
    body: ContinuityConfirmBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Human-confirmed promotion of a cross-AI continuity cluster into a Recovered Seed artifact."""
    ws_id = session.workspace_id
    try:
        comparison = compare_conversations(
            runtime,
            ws_id,
            body.conversation_ids,
            topic=body.title,
            synthesize=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    cluster = comparison["cluster"]
    evidence_manifest: list[dict[str, Any]] = []
    for node in cluster["timeline"]:
        ordinals = []
        if node.get("user_excerpt"):
            ordinals.append(int(node["user_excerpt"]["ordinal"]))
        for ex in node.get("assistant_excerpts") or []:
            ordinals.append(int(ex["ordinal"]))
        evidence_manifest.append(
            {
                "conversation_id": node["conversation_id"],
                "title": node["title"],
                "platform": node["platform"],
                "messages": sorted(set(ordinals))[:12],
            }
        )

    final_md = body.content_md.strip() or comparison["synthesis_md"]
    saved = runtime.repo.save_artifact(
        ws_id,
        kind=body.kind,
        title=body.title.strip(),
        content_md=final_md,
        created_by=session.user_id or "owner",
        project_id=body.project_id,
        seed_id=body.seed_id,
        evidence_manifest=evidence_manifest,
    )
    norm = archive_bridge.normalize_artifact(saved)
    archive_bridge.sync_artifact_to_legacy(runtime, ws_id, norm)
    return {
        "confirmed": True,
        "artifact": norm,
        "cluster_id": cluster["cluster_id"],
        "platforms": cluster["platform_labels"],
        "evidence_count": len(evidence_manifest),
    }
