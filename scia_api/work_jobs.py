"""Persistent background Deep Work job runner for SeedReflections Workspace.

Lets users launch long multi-step research, Python/Excel builds, and synthesis tasks
that keep running asynchronously even if they switch tabs or close the browser.
All jobs are strictly tenant-scoped by workspace_id and persisted in SQLite.
"""
from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Iterator


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class DeepWorkJobStore:
    """Tenant-scoped SQLite store + background executor for Workspace Deep Work jobs."""

    def __init__(self, db: Any, max_workers: int = 4) -> None:
        self._db = db
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="sr-deep-work")
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self._db.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS workspace_deep_jobs (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    user_id TEXT NOT NULL DEFAULT 'owner',
                    status TEXT NOT NULL DEFAULT 'queued',
                    prompt TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    tools_json TEXT NOT NULL DEFAULT '[]',
                    plan_json TEXT NOT NULL DEFAULT '[]',
                    files_json TEXT NOT NULL DEFAULT '[]',
                    drafts_json TEXT NOT NULL DEFAULT '[]',
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    routing_json TEXT NOT NULL DEFAULT '{}',
                    usage_json TEXT NOT NULL DEFAULT '{}',
                    final_text TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_deep_jobs_ws_created ON workspace_deep_jobs(workspace_id, created_at DESC)"
            )

    def _row_to_dict(self, row: Any) -> dict[str, Any]:
        def _loads(raw: Any, default: Any) -> Any:
            try:
                return json.loads(raw) if raw else default
            except Exception:
                return default

        return {
            "id": row["id"],
            "workspace_id": row["workspace_id"],
            "session_id": row["session_id"],
            "user_id": row["user_id"],
            "status": row["status"],
            "prompt": row["prompt"],
            "provider": row["provider"],
            "model": row["model"],
            "steps": _loads(row["steps_json"], []),
            "tools": _loads(row["tools_json"], []),
            "plan": _loads(row["plan_json"], []),
            "files": _loads(row["files_json"], []),
            "drafts": _loads(row["drafts_json"], []),
            "sources": _loads(row["sources_json"], []),
            "routing": _loads(row["routing_json"], {}),
            "usage": _loads(row["usage_json"], {}),
            "final_text": row["final_text"] or "",
            "error": row["error"] or "",
            "cancel_requested": bool(row["cancel_requested"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"] or "",
        }

    def create_job(
        self,
        workspace_id: str,
        session_id: str,
        user_id: str,
        prompt: str,
        provider: str,
        model: str,
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex
        now = _now()
        with self._lock, self._db.connect() as conn:
            conn.execute(
                """
                INSERT INTO workspace_deep_jobs (
                    id, workspace_id, session_id, user_id, status, prompt, provider, model, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)
                """,
                (job_id, workspace_id, session_id, user_id or "owner", prompt[:4000], provider, model, now, now),
            )
            row = conn.execute("SELECT * FROM workspace_deep_jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_dict(row)

    def get_job(self, workspace_id: str, job_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM workspace_deep_jobs WHERE workspace_id = ? AND id = ?",
                (workspace_id, job_id),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def list_jobs(self, workspace_id: str, *, session_id: str | None = None, limit: int = 12) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit or 12), 50))
        with self._db.connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM workspace_deep_jobs WHERE workspace_id = ? AND session_id = ? ORDER BY created_at DESC LIMIT ?",
                    (workspace_id, session_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM workspace_deep_jobs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
                    (workspace_id, lim),
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def request_cancel(self, workspace_id: str, job_id: str) -> dict[str, Any] | None:
        now = _now()
        with self._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM workspace_deep_jobs WHERE workspace_id = ? AND id = ?",
                (workspace_id, job_id),
            ).fetchone()
            if not row:
                return None
            status = row["status"]
            next_status = "cancelled" if status == "queued" else status
            completed = now if next_status == "cancelled" else (row["completed_at"] or "")
            conn.execute(
                "UPDATE workspace_deep_jobs SET cancel_requested = 1, status = ?, updated_at = ?, completed_at = ? WHERE id = ?",
                (next_status, now, completed, job_id),
            )
            updated = conn.execute("SELECT * FROM workspace_deep_jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_dict(updated)

    def is_cancelled(self, job_id: str) -> bool:
        with self._db.connect() as conn:
            row = conn.execute("SELECT cancel_requested FROM workspace_deep_jobs WHERE id = ?", (job_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def _update(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = _now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with self._lock, self._db.connect() as conn:
            conn.execute(f"UPDATE workspace_deep_jobs SET {cols} WHERE id = ?", vals)

    def submit(
        self,
        job_id: str,
        event_iterator_factory: Callable[[Callable[[], bool]], Iterator[tuple[str, dict[str, Any]]]],
    ) -> None:
        def _runner() -> None:
            if self.is_cancelled(job_id):
                self._update(job_id, status="cancelled", completed_at=_now())
                return
            self._update(job_id, status="running")
            steps: list[dict[str, Any]] = []
            tools: list[dict[str, Any]] = []
            plan: list[dict[str, str]] = []
            files: list[dict[str, Any]] = []
            drafts: list[dict[str, Any]] = []
            sources: list[dict[str, Any]] = []
            routing: dict[str, Any] = {}
            usage: dict[str, Any] = {}
            text_parts: list[str] = []
            had_error = ""
            try:
                for ev_type, data in event_iterator_factory(lambda: self.is_cancelled(job_id)):
                    if ev_type == "delta":
                        text_parts.append(str(data.get("text") or ""))
                    elif ev_type == "reset_draft":
                        text_parts.clear()
                    elif ev_type == "step":
                        sid = str(data.get("id") or "")
                        existing = next((s for s in steps if s.get("id") == sid), None)
                        if existing:
                            existing["status"] = data.get("status") or existing.get("status")
                            existing["label"] = data.get("label") or existing.get("label")
                        else:
                            steps.append({"id": sid, "label": data.get("label", ""), "status": data.get("status", "in_progress")})
                        self._update(job_id, steps_json=json.dumps(steps, ensure_ascii=False))
                    elif ev_type == "tool_call":
                        tools.append({
                            "id": data.get("id"),
                            "tool": data.get("tool"),
                            "label": data.get("label") or data.get("tool"),
                            "ok": None,
                        })
                        self._update(job_id, tools_json=json.dumps(tools[-30:], ensure_ascii=False))
                    elif ev_type == "tool_result":
                        tid = data.get("id")
                        for t in reversed(tools):
                            if t.get("id") == tid:
                                t["ok"] = bool(data.get("ok"))
                                if data.get("label"):
                                    t["label"] = data.get("label")
                                t["summary"] = str(data.get("summary") or "")[:240]
                                break
                        self._update(job_id, tools_json=json.dumps(tools[-30:], ensure_ascii=False))
                    elif ev_type == "plan":
                        plan = list(data.get("steps") or [])
                        self._update(job_id, plan_json=json.dumps(plan, ensure_ascii=False))
                    elif ev_type == "file_created" and isinstance(data.get("file"), dict):
                        files.append(data["file"])
                        self._update(job_id, files_json=json.dumps(files, ensure_ascii=False))
                    elif ev_type == "draft_created" and isinstance(data.get("artifact"), dict):
                        drafts.append(data["artifact"])
                        self._update(job_id, drafts_json=json.dumps(drafts, ensure_ascii=False))
                    elif ev_type == "error":
                        had_error = str(data.get("detail") or "Deep Work job failed.")
                    elif ev_type == "done":
                        sources = list(data.get("sources") or [])
                        routing = dict(data.get("routing") or {})
                        usage = dict(data.get("usage") or {})
                        if data.get("files"):
                            files = list(data["files"])
                        if data.get("plan"):
                            plan = list(data["plan"])
                final_status = "cancelled" if self.is_cancelled(job_id) else ("failed" if had_error else "completed")
                self._update(
                    job_id,
                    status=final_status,
                    steps_json=json.dumps(steps, ensure_ascii=False),
                    tools_json=json.dumps(tools[-30:], ensure_ascii=False),
                    plan_json=json.dumps(plan, ensure_ascii=False),
                    files_json=json.dumps(files, ensure_ascii=False),
                    drafts_json=json.dumps(drafts, ensure_ascii=False),
                    sources_json=json.dumps(sources, ensure_ascii=False),
                    routing_json=json.dumps(routing, ensure_ascii=False),
                    usage_json=json.dumps(usage, ensure_ascii=False),
                    final_text="".join(text_parts).strip(),
                    error=had_error,
                    completed_at=_now(),
                )
            except Exception as exc:
                self._update(job_id, status="failed", error=str(exc)[:500], completed_at=_now())

        self._executor.submit(_runner)
