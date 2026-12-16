"""Standalone Module System, Conversation-Card LLM Classifier, Context Packets,
Portfolio Ask, On-Demand 4-Layer Dissection, and Per-Provider Config Slot routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_api.module_system import CANONICAL_MODULE_SETS, LLMCallError, ModuleSystemStore

router = APIRouter(prefix="/api/v2", tags=["modules"])


def _get_store(runtime: AppRuntime) -> ModuleSystemStore:
    store = getattr(runtime, "module_system", None)
    if store is None:
        raise HTTPException(status_code=503, detail="Standalone Module System store is not initialized.")
    return store


class SyncArchiveBody(BaseModel):
    limit: int = Field(default=10000, ge=1, le=50000)


class ClassifyStartBody(BaseModel):
    provider_slot: str = Field(default="", max_length=40)
    batch_size: int = Field(default=10, ge=1, le=12)
    limit: int | None = Field(default=None, ge=1, le=10000)
    resume_failed_only: bool = Field(default=False)
    force_reclassify: bool = Field(default=False)
    conversation_ids: list[str] | None = Field(default=None)
    sync_first: bool = Field(default=False)


class ReassignSessionBody(BaseModel):
    conversation_id: str = Field(..., min_length=1, max_length=200)
    module_set: str = Field(..., min_length=1, max_length=80)
    project_module: str | None = Field(default=None, max_length=120)
    value_tier: str | None = Field(default=None, max_length=40)
    core_ideal: str | None = Field(default=None, max_length=600)


class MergeProjectsBody(BaseModel):
    source_project_module: str = Field(..., min_length=1, max_length=120)
    target_project_module: str = Field(..., min_length=1, max_length=120)
    target_module_set: str | None = Field(default=None, max_length=80)


class ContextPacketBody(BaseModel):
    module_set: str = Field(default="", max_length=80)
    project_module: str = Field(default="", max_length=120)
    topic: str = Field(default="", max_length=200)
    max_chars: int = Field(default=16000, ge=2000, le=64000)
    include_4layer: bool = Field(default=True)


class PortfolioAskBody(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    provider_slot: str = Field(default="", max_length=40)
    module_set: str = Field(default="", max_length=80)
    exclude_personal: bool = Field(default=True)


class DissectBody(BaseModel):
    conversation_id: str = Field(default="", max_length=200)
    project_module: str = Field(default="", max_length=120)
    module_set: str = Field(default="", max_length=80)
    max_conversations: int = Field(default=5, ge=1, le=15)
    provider_slot: str = Field(default="", max_length=40)


class ProviderSlotSaveBody(BaseModel):
    slot: str = Field(..., min_length=1, max_length=40)
    api_url: str | None = Field(default=None, max_length=400)
    model: str | None = Field(default=None, max_length=160)
    api_key: str | None = Field(default=None, max_length=400)
    provider_kind: str | None = Field(default=None, max_length=40)
    set_active: bool = Field(default=True)
    temporary_key: bool = Field(default=False)


class ProviderTestBody(BaseModel):
    slot: str = Field(default="", max_length=40)
    api_url: str | None = Field(default=None, max_length=400)
    model: str | None = Field(default=None, max_length=160)
    api_key: str | None = Field(default=None, max_length=400)


# ---- Module System Registry & Classification Routes ------------------------

@router.get("/modules/overview")
def modules_overview(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    data = store.get_overview(session.workspace_id)
    data["canonical_module_sets"] = CANONICAL_MODULE_SETS
    return data


@router.get("/modules/sessions")
def modules_sessions(
    module_set: str = Query(default="", max_length=80),
    project_module: str = Query(default="", max_length=120),
    value_tier: str = Query(default="", max_length=40),
    status: str = Query(default="", max_length=40),
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    return store.list_sessions(
        session.workspace_id,
        module_set=module_set,
        project_module=project_module,
        value_tier=value_tier,
        status=status,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("/modules/sync-archive")
def modules_sync_archive(
    body: SyncArchiveBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    return store.sync_from_archive(runtime, session.workspace_id, limit=body.limit)


@router.post("/modules/classify/start")
def modules_classify_start(
    body: ClassifyStartBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    if body.sync_first:
        store.sync_from_archive(runtime, session.workspace_id)
    try:
        return store.start_classification_background(
            session.workspace_id,
            provider_slot=body.provider_slot or None,
            batch_size=body.batch_size,
            limit=body.limit,
            resume_failed_only=body.resume_failed_only,
            force_reclassify=body.force_reclassify,
            conversation_ids=body.conversation_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/modules/classify/status")
def modules_classify_status(
    job_id: str = Query(default="", max_length=64),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    job = store.get_job_status(session.workspace_id, job_id) if job_id else store.get_latest_job_status(session.workspace_id)
    return {"job": job}


@router.post("/modules/classify/pause")
def modules_classify_pause(
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    return store.pause_classification(session.workspace_id)


@router.post("/modules/reassign-session")
def modules_reassign_session(
    body: ReassignSessionBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    try:
        updated = store.reassign_session(
            session.workspace_id,
            body.conversation_id,
            module_set=body.module_set,
            project_module=body.project_module,
            value_tier=body.value_tier,
            core_ideal=body.core_ideal,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"updated": True, "session": updated}


@router.post("/modules/merge-projects")
def modules_merge_projects(
    body: MergeProjectsBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    try:
        return store.merge_project_modules(
            session.workspace_id,
            body.source_project_module,
            body.target_project_module,
            target_module_set=body.target_module_set,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/modules/context-packet")
def modules_context_packet(
    body: ContextPacketBody,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    return store.build_context_packet(
        session.workspace_id,
        module_set=body.module_set,
        project_module=body.project_module,
        topic=body.topic,
        max_chars=body.max_chars,
        include_4layer=body.include_4layer,
    )


@router.post("/modules/portfolio-ask")
def modules_portfolio_ask(
    body: PortfolioAskBody,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    try:
        return store.ask_portfolio(
            session.workspace_id,
            body.question,
            provider_slot=body.provider_slot or None,
            module_set=body.module_set,
            exclude_personal=body.exclude_personal,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except LLMCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.post("/modules/dissect")
def modules_dissect_on_demand(
    body: DissectBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    try:
        return store.dissect_on_demand(
            runtime,
            session.workspace_id,
            conversation_id=body.conversation_id,
            project_module=body.project_module,
            module_set=body.module_set,
            max_conversations=body.max_conversations,
            provider_slot=body.provider_slot or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except LLMCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.get("/modules/dissections")
def modules_list_dissections(
    module_set: str = Query(default="", max_length=80),
    project_module: str = Query(default="", max_length=120),
    conversation_id: str = Query(default="", max_length=200),
    limit: int = Query(default=100, ge=1, le=300),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    items = store.list_dissections(
        session.workspace_id,
        module_set=module_set,
        project_module=project_module,
        conversation_id=conversation_id,
        limit=limit,
    )
    return {"count": len(items), "dissections": items}


@router.post("/modules/export-qwen-training-jsonl")
def modules_export_qwen_jsonl(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    jsonl_body, count = store.export_qwen_training_jsonl(runtime, session.workspace_id)
    return Response(
        content=jsonl_body.encode("utf-8"),
        media_type="application/x-ndjson; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="seedreflections-qwen-scia-4layer.jsonl"',
            "X-Exported-Examples": str(count),
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---- Per-Provider Saved Config Slots + Live Test Button --------------------

@router.get("/settings/provider-slots")
def get_provider_slots(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    return store.list_provider_slots(session.workspace_id)


@router.post("/settings/provider-slots")
def save_provider_slot(
    body: ProviderSlotSaveBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    try:
        return store.save_provider_slot(
            session.workspace_id,
            body.slot,
            api_url=body.api_url,
            model=body.model,
            api_key=body.api_key,
            provider_kind=body.provider_kind,
            set_active=body.set_active,
            temporary_key=body.temporary_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/settings/test")
def test_provider_slot(
    body: ProviderTestBody,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    store = _get_store(runtime)
    try:
        return store.test_provider_slot(
            session.workspace_id,
            body.slot or None,
            override_url=body.api_url,
            override_model=body.model,
            override_key=body.api_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
