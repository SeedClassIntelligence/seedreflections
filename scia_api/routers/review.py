"""Review Inbox, candidate analysis, immutable review ledger, and relationships."""
from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import archive_store
import tenant_archive_store
import workspace_store
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

router = APIRouter(prefix="/api/v2", tags=["review"])

_VALID_STATUSES = {"pending", "deferred", "accepted", "rejected"}


class ReviewActionBody(BaseModel):
    action: str = Field(..., min_length=1, max_length=32)
    note: str = Field(default="", max_length=1000)
    title: str | None = Field(default=None, max_length=400)
    intent: str | None = Field(default=None, max_length=4000)
    project_id: str | None = Field(default=None, max_length=128)
    next_action: str | None = Field(default=None, max_length=500)


class AiDeepMapBody(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=160)
    limit: int = Field(default=5, ge=1, le=20)
    provider: str | None = Field(default=None, max_length=48)
    model: str | None = Field(default=None, max_length=160)
    billed: str | None = Field(default=None, max_length=24)


class BulkReviewBody(BaseModel):
    action: str = Field(..., min_length=1, max_length=24)
    scope: str = Field(default="rule_based", max_length=32)
    kind: str | None = Field(default=None, max_length=64)
    platform: str | None = Field(default=None, max_length=64)
    q: str | None = Field(default=None, max_length=300)
    batch_id: str | None = Field(default=None, max_length=120)


class BulkReviewUndoBody(BaseModel):
    batch_id: str = Field(..., min_length=1, max_length=120)


class BulkLinkReviewBody(BaseModel):
    action: str = Field(..., min_length=1, max_length=24)
    scope: str = Field(default="all_pending", max_length=32)
    max_score: float = Field(default=1.0, ge=0.0, le=1.0)


def _normalize_repo_candidate(item: dict[str, Any]) -> dict[str, Any]:
    out = dict(item)
    out.setdefault("id", out.get("candidate_id") or "")
    out.setdefault("kind", out.get("candidate_type") or "idea")
    out.setdefault("interpretation", out.get("summary") or "")
    return out


@router.get("/candidates")
def list_candidates(
    status: str = Query(default="pending"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    kind: str | None = Query(default=None, max_length=64),
    source: str | None = Query(default=None, max_length=64),
    platform: str | None = Query(default=None, max_length=64),
    method: str | None = Query(default=None, max_length=24),
    q: str | None = Query(default=None, max_length=300),
    sort: str = Query(default="newest", max_length=32),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    if status not in _VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Unknown review status")
    ws_id = session.workspace_id
    source_filter = (source or platform or "").strip() or None
    kind_filter = (kind or "").strip() or None
    method_filter = (method or "").strip().lower() or None
    if method_filter not in {None, "ai", "rule"}:
        method_filter = None
    query_filter = (q or "").strip() or None

    primary_total = runtime.repo.count_candidates(ws_id, status=status)
    if not runtime.legacy_data_bridge:
        items = [_normalize_repo_candidate(c) for c in runtime.repo.list_candidates(ws_id, status=status, limit=limit, offset=offset)]
        return {
            "candidates": items,
            "total": primary_total,
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(items)) < primary_total,
        }

    # Bridge legacy archive_store / tenant_archive_store candidates alongside UnifiedArchiveRepository.
    try:
        if ws_id == "local":
            legacy_total = int(archive_store.count_candidates(status, kind_filter, source_filter, query_filter, method=method_filter))
        else:
            legacy_total = int(tenant_archive_store.count_candidates(ws_id, status, kind_filter, source_filter, query_filter, method=method_filter))
    except Exception:
        legacy_total = 0

    if primary_total == 0:
        try:
            if ws_id == "local":
                legacy_items = archive_store.list_candidates(
                    status,
                    limit=limit,
                    offset=offset,
                    kind=kind_filter,
                    platform=source_filter,
                    query=query_filter,
                    sort=sort,
                    method=method_filter,
                )
            else:
                legacy_items = tenant_archive_store.list_candidates(
                    ws_id,
                    status,
                    limit=limit,
                    offset=offset,
                    kind=kind_filter,
                    platform=source_filter,
                    query=query_filter,
                    sort=sort,
                    method=method_filter,
                )
        except Exception:
            legacy_items = []
        return {
            "candidates": legacy_items,
            "total": legacy_total,
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(legacy_items)) < legacy_total,
        }

    # Merge primary + legacy when both stores contain candidates.
    primary_raw = runtime.repo.list_candidates(ws_id, status=status, limit=max(limit + offset, 250), offset=0)
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in primary_raw:
        norm = _normalize_repo_candidate(raw)
        if kind_filter and str(norm.get("kind") or "").lower() != kind_filter.lower():
            continue
        if source_filter and str(norm.get("platform") or norm.get("source_provider") or "").lower() != source_filter.lower():
            continue
        em = str(norm.get("extraction_method") or "").lower()
        if method_filter == "ai" and not em.startswith("ai_architectural"):
            continue
        if method_filter == "rule" and em.startswith("ai_architectural"):
            continue
        if query_filter:
            hay = f"{norm.get('title','')} {norm.get('interpretation','')} {norm.get('excerpt','')}".lower()
            if query_filter.lower() not in hay:
                continue
        cid = str(norm.get("id") or "")
        if cid and cid not in seen:
            seen.add(cid)
            merged.append(norm)

    try:
        if ws_id == "local":
            legacy_items = archive_store.list_candidates(
                status, limit=max(limit + offset, 250), offset=0, kind=kind_filter, platform=source_filter, query=query_filter, sort=sort, method=method_filter
            )
        else:
            legacy_items = tenant_archive_store.list_candidates(
                ws_id, status, limit=max(limit + offset, 250), offset=0, kind=kind_filter, platform=source_filter, query=query_filter, sort=sort, method=method_filter
            )
    except Exception:
        legacy_items = []
    for item in legacy_items:
        cid = str(item.get("id") or "")
        if cid and cid not in seen:
            seen.add(cid)
            merged.append(item)

    total = max(len(merged), legacy_total)
    page = merged[offset : offset + limit]
    return {
        "candidates": page,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + len(page)) < total,
    }


@router.post("/candidates/analyze")
def analyze_archive(
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    return runtime.worker.run_two_pass_analysis(session.workspace_id)


@router.get("/analysis/ai-map/plan")
def ai_architectural_map_plan(
    conversation_id: str | None = Query(default=None, max_length=160),
    limit: int = Query(default=5, ge=1, le=20),
    provider: str | None = Query(default=None, max_length=48),
    model: str | None = Query(default=None, max_length=160),
    billed: str | None = Query(default=None, max_length=24),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Preview the model, account, targets, and transcript sampling before running AI Deep Map."""
    from scia_api.ai_architectural_mapper import preview_mapper_plan

    try:
        return preview_mapper_plan(
            runtime,
            session.workspace_id,
            conversation_id=conversation_id,
            limit=limit,
            provider=provider,
            model=model,
            billed=billed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/analysis/ai-map")
def ai_architectural_map(
    body: AiDeepMapBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Run spend-governed AI Architectural Mapping on 1 conversation or a bounded batch (<= 20)."""
    from model_invoke import ModelCallError
    from scia_api.ai_architectural_mapper import run_ai_architectural_map

    try:
        return run_ai_architectural_map(
            runtime,
            session.workspace_id,
            conversation_id=body.conversation_id,
            limit=body.limit,
            provider=body.provider,
            model=body.model,
            billed=body.billed,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.post("/candidates/{candidate_id}/review")
def review_candidate(
    candidate_id: str,
    body: ReviewActionBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    ws_id = session.workspace_id
    # 1. Try UnifiedArchiveRepository first (if candidate exists there)
    try:
        updated = runtime.repo.review_candidate(
            ws_id,
            candidate_id,
            body.action,
            actor_id=session.user_id or "owner",
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if updated:
        runtime.event_bus.publish(
            ws_id,
            "candidate.reviewed",
            {"candidate_id": candidate_id, "status": updated["status"], "action": body.action},
        )
        return {"candidate": updated, "status": updated["status"]}

    if not runtime.legacy_data_bridge:
        raise HTTPException(status_code=404, detail="Candidate not found")

    # 2. Fall back to legacy archive_store / tenant_archive_store (hosted & local mapped seeds)
    try:
        action = body.action
        if ws_id != "local" and action == "accept":
            import server as legacy_server

            result = workspace_store.accept_tenant_candidate(
                ws_id,
                candidate_id,
                body.project_id,
                body.title,
                body.intent,
                body.next_action,
            )
            try:
                result["relationships_created"] = len(legacy_server.materialize_tenant_relationships(ws_id))
            except Exception:
                result["relationships_created"] = 0
            runtime.event_bus.publish(
                ws_id,
                "candidate.reviewed",
                {"candidate_id": candidate_id, "status": "accepted", "action": action},
            )
            return result

        workspace = None
        if action == "accept":
            workspace = workspace_store.load_workspace(workspace_id=ws_id)
            if body.project_id and not any(
                (item.get("project_id") or item.get("id")) == body.project_id
                for item in workspace.get("projects", [])
            ):
                raise HTTPException(status_code=400, detail="Project not found")

        candidate = (
            archive_store.review_candidate(candidate_id, action)
            if ws_id == "local"
            else tenant_archive_store.review(ws_id, candidate_id, action)
        )
        result: dict[str, Any] = {"candidate": candidate, "status": candidate["status"]}
        if workspace is not None:
            now = datetime.now().isoformat()
            if candidate.get("kind") == "decision":
                entity_id = uuid.uuid4().hex
                workspace.setdefault("decisions", []).append(
                    {
                        "decision_id": entity_id,
                        "project_id": body.project_id,
                        "candidate_id": candidate_id,
                        "statement": str(body.title or candidate["title"]),
                        "rationale": str(body.intent or candidate["interpretation"]),
                        "status": "active",
                        "source_conversation_id": candidate["conversation_id"],
                        "source_message_id": candidate["message_id"],
                        "created_at": now,
                    }
                )
                result["decision_id"] = entity_id
            else:
                entity_id = uuid.uuid4().hex
                workspace.setdefault("seeds", []).append(
                    {
                        "seed_id": entity_id,
                        "project_id": body.project_id,
                        "candidate_id": candidate_id,
                        "title": str(body.title or candidate["title"]),
                        "intent": str(body.intent or candidate["interpretation"]),
                        "status": "Active",
                        "continuity_status": "User Confirmed",
                        "source_conversation_id": candidate["conversation_id"],
                        "source_message_id": candidate["message_id"],
                        "next_action": str(
                            body.next_action or "Review the source context and choose the next concrete action."
                        ),
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                result["seed_id"] = entity_id
            workspace_store.save_workspace(workspace, ws_id, "candidate_accepted")
            try:
                if ws_id == "local":
                    import server as legacy_server

                    linked_ws = workspace_store.load_workspace(workspace_id="local")
                    linked = legacy_server.materialize_confirmed_candidate_links(linked_ws)
                    if linked:
                        workspace_store.save_workspace(linked_ws, "local", "relationship_materialized")
                    result["relationships_created"] = len(linked)
                else:
                    import server as legacy_server

                    result["relationships_created"] = len(legacy_server.materialize_tenant_relationships(ws_id))
            except Exception:
                result["relationships_created"] = 0
        runtime.event_bus.publish(
            ws_id,
            "candidate.reviewed",
            {"candidate_id": candidate_id, "status": result["status"], "action": action},
        )
        return result
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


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


@router.get("/candidates/bulk-preview")
def bulk_review_preview(
    scope: str = Query(default="rule_based", max_length=32),
    kind: str | None = Query(default=None, max_length=64),
    platform: str | None = Query(default=None, max_length=64),
    q: str | None = Query(default=None, max_length=300),
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Preview exact counts and samples before dismissing phrase-scan findings in bulk."""
    ws_id = session.workspace_id
    try:
        res = (
            archive_store.bulk_review_preview(
                scope=scope,
                kind=(kind or "").strip() or None,
                platform=(platform or "").strip() or None,
                query=(q or "").strip() or None,
            )
            if ws_id == "local"
            else tenant_archive_store.bulk_review_preview(
                ws_id,
                scope=scope,
                kind=(kind or "").strip() or None,
                platform=(platform or "").strip() or None,
                query=(q or "").strip() or None,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"ok": True, **res}


@router.post("/candidates/bulk-review")
def bulk_review_candidates(
    body: BulkReviewBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Bulk-dismiss or defer candidates, or undo a specific batch_id (default scope preserves AI architectural findings)."""
    ws_id = session.workspace_id
    try:
        res = (
            archive_store.bulk_review_candidates(
                body.action,
                scope=body.scope,
                kind=body.kind,
                platform=body.platform,
                query=body.q,
                batch_id=body.batch_id,
            )
            if ws_id == "local"
            else tenant_archive_store.bulk_review(
                ws_id,
                body.action,
                scope=body.scope,
                kind=body.kind,
                platform=body.platform,
                query=body.q,
                batch_id=body.batch_id,
            )
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    runtime.event_bus.publish(
        ws_id,
        "candidate.bulk_reviewed",
        {"action": body.action, "scope": body.scope, "updated": res.get("updated", 0), "batch_id": res.get("batch_id")},
    )
    return {"ok": True, **res}


@router.post("/candidates/bulk-review/undo")
def undo_bulk_review_candidates(
    body: BulkReviewUndoBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Undo a single prior bulk review batch by its exact batch_id and recorded prior statuses."""
    ws_id = session.workspace_id
    try:
        res = (
            archive_store.undo_bulk_review(body.batch_id)
            if ws_id == "local"
            else tenant_archive_store.undo_bulk_review(ws_id, body.batch_id)
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    runtime.event_bus.publish(
        ws_id,
        "candidate.bulk_review_undone",
        {"batch_id": body.batch_id, "restored": res.get("restored", 0)},
    )
    return {"ok": True, **res}


@router.post("/relationships/bulk-review")
def bulk_review_relationships(
    body: BulkLinkReviewBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Bulk-dismiss or defer noisy lexical relationship suggestions in one click."""
    ws_id = session.workspace_id
    try:
        res = (
            archive_store.bulk_review_links(
                body.action,
                scope=body.scope,
                max_score=body.max_score,
            )
            if ws_id == "local"
            else tenant_archive_store.bulk_review_links(
                ws_id,
                body.action,
                scope=body.scope,
                max_score=body.max_score,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    runtime.event_bus.publish(
        ws_id,
        "relationship.bulk_reviewed",
        {"action": body.action, "scope": body.scope, "updated": res.get("updated", 0)},
    )
    return {"ok": True, **res}
