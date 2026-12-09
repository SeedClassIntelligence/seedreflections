"""Tenant-scoped Project isolation store: conversation/doc membership and custom per-project instructions.

Strictly isolated by workspace_id in SQLite so entering a Project walls off archive search,
analytics, Working Memory, threads, and drafts to only that Project's assigned sources.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from scia_store.archive_repo import _require_workspace


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ProjectIsolationStore:
    """Stores per-project conversation assignments and standing custom instructions."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_conversations (
                    workspace_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    added_at TEXT NOT NULL,
                    PRIMARY KEY (workspace_id, project_id, conversation_id)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_proj_conv_ws_proj ON project_conversations(workspace_id, project_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_proj_conv_ws_conv ON project_conversations(workspace_id, conversation_id)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_settings (
                    workspace_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    instructions TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (workspace_id, project_id)
                )
                """
            )

    def add_conversations(self, workspace_id: str, project_id: str, conversation_ids: list[str]) -> int:
        ws = _require_workspace(workspace_id)
        pid = str(project_id or "").strip()
        if not pid:
            raise ValueError("project_id is required")
        cleaned = [str(cid).strip() for cid in (conversation_ids or []) if str(cid or "").strip()]
        if not cleaned:
            return 0
        now = _now()
        added = 0
        with self.db.connect() as conn:
            for cid in cleaned:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO project_conversations (workspace_id, project_id, conversation_id, added_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (ws, pid, cid, now),
                )
                added += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        return added

    def remove_conversation(self, workspace_id: str, project_id: str, conversation_id: str) -> bool:
        ws = _require_workspace(workspace_id)
        pid = str(project_id or "").strip()
        cid = str(conversation_id or "").strip()
        if not pid or not cid:
            return False
        with self.db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM project_conversations WHERE workspace_id = ? AND project_id = ? AND conversation_id = ?",
                (ws, pid, cid),
            )
        return bool(cur.rowcount and cur.rowcount > 0)

    def list_conversation_ids(self, workspace_id: str, project_id: str) -> set[str]:
        ws = _require_workspace(workspace_id)
        pid = str(project_id or "").strip()
        if not pid:
            return set()
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT conversation_id FROM project_conversations WHERE workspace_id = ? AND project_id = ?",
                (ws, pid),
            ).fetchall()
        return {str(r["conversation_id"]) for r in rows}

    def list_project_ids_for_conversation(self, workspace_id: str, conversation_id: str) -> list[str]:
        ws = _require_workspace(workspace_id)
        cid = str(conversation_id or "").strip()
        if not cid:
            return []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT project_id FROM project_conversations WHERE workspace_id = ? AND conversation_id = ? ORDER BY added_at ASC",
                (ws, cid),
            ).fetchall()
        return [str(r["project_id"]) for r in rows]

    def counts_by_project(self, workspace_id: str) -> dict[str, int]:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT project_id, COUNT(*) AS cnt FROM project_conversations WHERE workspace_id = ? GROUP BY project_id",
                (ws,),
            ).fetchall()
        return {str(r["project_id"]): int(r["cnt"]) for r in rows}

    def get_instructions(self, workspace_id: str, project_id: str) -> str:
        ws = _require_workspace(workspace_id)
        pid = str(project_id or "").strip()
        if not pid:
            return ""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT instructions FROM project_settings WHERE workspace_id = ? AND project_id = ?",
                (ws, pid),
            ).fetchone()
        return str(row["instructions"]) if row and row["instructions"] else ""

    def set_instructions(self, workspace_id: str, project_id: str, instructions: str) -> str:
        ws = _require_workspace(workspace_id)
        pid = str(project_id or "").strip()
        if not pid:
            raise ValueError("project_id is required")
        cleaned = str(instructions or "").strip()[:8000]
        now = _now()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO project_settings (workspace_id, project_id, instructions, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(workspace_id, project_id) DO UPDATE SET
                    instructions = excluded.instructions,
                    updated_at = excluded.updated_at
                """,
                (ws, pid, cleaned, now),
            )
        return cleaned

    def all_instructions(self, workspace_id: str) -> dict[str, str]:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT project_id, instructions FROM project_settings WHERE workspace_id = ?",
                (ws,),
            ).fetchall()
        return {str(r["project_id"]): str(r["instructions"] or "") for r in rows}
