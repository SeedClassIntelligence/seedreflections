"""Isolated Project management routes: summary, conversation/doc membership, bulk assign, and custom instructions."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import workspace_store
from scia_api import archive_bridge
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_store.project_isolation import ProjectIsolationStore
from scia_store.work_repo import WorkSessionRepository

router = APIRouter(prefix="/api/v2/projects", tags=["projects"])


def get_project_store(runtime: AppRuntime) -> ProjectIsolationStore:
    store = getattr(runtime, "project_store", None)
    if store is None:
        store = ProjectIsolationStore(runtime.repo.db)
        runtime.project_store = store
    return store


def _load_workspace_projects(workspace_id: str) -> list[dict[str, Any]]:
    try:
        ws = workspace_store.load_workspace(workspace_id=workspace_id) or {}
    except Exception:
        ws = {}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in ws.get("projects") or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("project_id") or p.get("id") or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        out.append({
            "project_id": pid,
            "id": pid,
            "name": str(p.get("name") or p.get("title") or "Untitled Project"),
            "description": str(p.get("description") or ""),
            "created_at": str(p.get("created_at") or ""),
        })
    return out


def find_project_meta(workspace_id: str, project_id: str) -> dict[str, Any] | None:
    pid = str(project_id or "").strip()
    if not pid:
        return None
    for p in _load_workspace_projects(workspace_id):
        if p["project_id"] == pid:
            return p
    return None


class CreateIsolatedProjectBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    instructions: str = Field(default="", max_length=8000)
    match_query: str = Field(default="", max_length=200)
    conversation_ids: list[str] = Field(default_factory=list, max_length=500)


class AssignConversationsBody(BaseModel):
    conversation_ids: list[str] = Field(default_factory=list, max_length=500)
    match_query: str = Field(default="", max_length=200)


class UpdateInstructionsBody(BaseModel):
    instructions: str = Field(default="", max_length=8000)


@router.get("/summary")
def list_projects_summary(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """List all workspace projects enriched with assigned conversation counts, thread counts, and custom instructions."""
    ws_id = session.workspace_id
    pstore = get_project_store(runtime)
    projects = _load_workspace_projects(ws_id)
    counts = pstore.counts_by_project(ws_id)
    instr_map = pstore.all_instructions(ws_id)
    work_repo = WorkSessionRepository(runtime.repo)
    sessions = work_repo.list_sessions(ws_id, limit=100)
    thread_counts: dict[str, int] = {}
    for s in sessions:
        pid = str(s.get("project_id") or "").strip()
        if pid:
            thread_counts[pid] = thread_counts.get(pid, 0) + 1

    enriched = []
    for p in projects:
        pid = p["project_id"]
        enriched.append({
            **p,
            "conversation_count": counts.get(pid, 0),
            "thread_count": thread_counts.get(pid, 0),
            "instructions": instr_map.get(pid, ""),
        })
    return {"projects": enriched, "total": len(enriched)}


@router.post("/isolated", status_code=201)
def create_isolated_project(
    body: CreateIsolatedProjectBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Create a project with optional standing instructions and immediate conversation assignment."""
    ws_id = session.workspace_id
    ws = workspace_store.load_workspace(workspace_id=ws_id) or {}
    projects = list(ws.get("projects") or [])
    pid = "proj_" + uuid.uuid4().hex[:12]
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    record = {
        "project_id": pid,
        "id": pid,
        "name": body.name.strip(),
        "description": body.description.strip(),
        "created_at": now,
    }
    projects.append(record)
    ws["projects"] = projects
    workspace_store.save_workspace(ws, workspace_id=ws_id)

    with runtime.repo.db.connect() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO projects(id, workspace_id, name, status, goal_summary, created_at, updated_at)
               VALUES(?, ?, ?, 'active', ?, ?, ?)""",
            (pid, ws_id, record["name"], record["description"], now, now),
        )

    pstore = get_project_store(runtime)
    if body.instructions.strip():
        pstore.set_instructions(ws_id, pid, body.instructions.strip())

    to_add: list[str] = list(body.conversation_ids or [])
    if body.match_query.strip():
        matches, _ = archive_bridge.list_conversations(
            runtime, ws_id, query=body.match_query.strip(), limit=1500, offset=0
        )
        for m in matches:
            cid = str(m.get("conversation_id") or m.get("id") or "").strip()
            if cid:
                to_add.append(cid)
    assigned = pstore.add_conversations(ws_id, pid, to_add) if to_add else 0
    return {
        "project": {
            **record,
            "instructions": body.instructions.strip(),
            "conversation_count": assigned,
            "thread_count": 0,
        },
        "assigned": assigned,
    }


@router.get("/{project_id}/workspace")
def get_project_workspace_state(
    project_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    ws_id = session.workspace_id
    meta = find_project_meta(ws_id, project_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Project not found")
    pstore = get_project_store(runtime)
    conv_ids = sorted(pstore.list_conversation_ids(ws_id, project_id))
    instructions = pstore.get_instructions(ws_id, project_id)
    return {
        "project": {
            **meta,
            "instructions": instructions,
            "conversation_count": len(conv_ids),
        },
        "conversation_ids": conv_ids,
    }


@router.put("/{project_id}/instructions")
def update_project_instructions(
    project_id: str,
    body: UpdateInstructionsBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    ws_id = session.workspace_id
    if not find_project_meta(ws_id, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    pstore = get_project_store(runtime)
    saved = pstore.set_instructions(ws_id, project_id, body.instructions)
    return {"project_id": project_id, "instructions": saved}


@router.post("/{project_id}/conversations")
def assign_conversations_to_project(
    project_id: str,
    body: AssignConversationsBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Assign explicit conversation IDs and/or all archive conversations matching `match_query` to this Project."""
    ws_id = session.workspace_id
    if not find_project_meta(ws_id, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    pstore = get_project_store(runtime)
    to_add: list[str] = list(body.conversation_ids or [])
    if body.match_query.strip():
        matches, _ = archive_bridge.list_conversations(
            runtime, ws_id, query=body.match_query.strip(), limit=1500, offset=0
        )
        for m in matches:
            cid = str(m.get("conversation_id") or m.get("id") or "").strip()
            if cid:
                to_add.append(cid)
    added = pstore.add_conversations(ws_id, project_id, to_add)
    total = len(pstore.list_conversation_ids(ws_id, project_id))
    return {"project_id": project_id, "added": added, "conversation_count": total}


@router.delete("/{project_id}/conversations/{conversation_id}")
def remove_conversation_from_project(
    project_id: str,
    conversation_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    ws_id = session.workspace_id
    pstore = get_project_store(runtime)
    removed = pstore.remove_conversation(ws_id, project_id, conversation_id)
    total = len(pstore.list_conversation_ids(ws_id, project_id))
    return {"project_id": project_id, "removed": removed, "conversation_count": total}
